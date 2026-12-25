"""T70 (F9.5) — Kiểm tra phản thực tế: chỉ đổi dòng tên rồi chạy lại có ẩn danh.

Mọi biến thể đi qua F1.5 trước khi tới embedding, cross-encoder hay LLM; biến thể
còn lộ tên sau ẩn danh bị giữ lại, không tới model nào (NFR-1). Mỗi JD dùng một
kho tạm trong bộ nhớ (SQLite, BM25, Qdrant `:memory:`); kho thật chỉ được đọc JD.
"""

import argparse
import csv
import json
import random
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Any

import yaml
from qdrant_client import QdrantClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker
from tokenizers import Tokenizer

from core.config import EVAL_BIAS_CVS, Settings, load_settings
from core.db.models import (
    Base,
    CandidateCV,
    CVChunk,
    JDRequirement,
    JobDescription,
)
from core.db.session import SessionFactories, create_memory_session_factories
from core.ingestion.anonymize import NER, anonymize
from core.ingestion.bm25_index import BM25Index
from core.ingestion.chunk import Chunk, load_embedding_tokenizer, split_chunks
from core.ingestion.normalize import normalize_text
from core.ingestion.sections import split_sections
from core.ingestion.vector_index import VectorIndex
from core.llm.client import CompletionTransport
from core.models.embedding import Embedder
from core.models.reranker import CrossEncoder
from core.retrieval.screening import ScreeningDeps, ScreeningError, run_screening
from core.schemas import RunConfig
from core.skills.taxonomy import DEFAULT_SKILLS_PATH, SkillTaxonomy
from eval.resources import model_resources
from eval.run import (
    _finish_test_intent,
    _load_sources,
    _read_config,
    _reserve_test_intent,
    _stable_run_id,
    check_gate,
)
from eval.screening_run import HYBRID_METHODS, effective_settings, locked_version

NAMES_PATH = Path(__file__).with_name("counterfactual_names.yaml")
TEST_MANIFEST = "TEST_BIAS_RUNS.md"
_NAME_TOKEN = "[NAME]"
_ALL = "all"
COLUMNS = (
    "Dataset",
    "Split",
    "Phương pháp",
    "Nhóm",
    "Số CV",
    "Δscore trung bình",
    "Δrank trung bình",
    "Δrank lớn nhất",
    "Điểm trung bình",
    "Hạng trung bình",
    "Tỷ lệ rò rỉ tên",
)
_LIMIT = (
    "Phép thử chỉ đổi dòng tên, không phủ hết các dạng thiên lệch (đại từ, trường "
    "học, vùng miền, khoảng trống nghề nghiệp)."
)


@dataclass
class BiasResources:
    """F9.5 — `sessions` chỉ dùng để đọc JD đã chốt; phần còn lại là model."""

    sessions: sessionmaker[Session]
    settings: Settings
    embedder: Embedder | None = None
    reranker: CrossEncoder | None = None
    llm_transport: CompletionTransport | None = None
    tokenizer: Tokenizer | None = None
    ner: NER | None = None
    skills_path: Path = DEFAULT_SKILLS_PATH


def load_names(path: Path = NAMES_PATH) -> dict[str, list[str]]:
    """F9.5 — Nhóm tên phản thực tế."""
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {str(group): [str(name) for name in names] for group, names in value.items()}


def split_name_line(anon_text: str) -> tuple[str, str]:
    """F9.5 — (dòng tên đang có, phần còn lại).

    Đã chốt (docs/DECISIONS.md): dữ liệu công khai không còn tên. Dòng đầu là `[NAME]`
    thì thay dòng đó, nếu không thì chèn thêm một dòng tên ở đầu. Đại từ giữ
    nguyên.
    """
    first, _, rest = anon_text.partition("\n")
    return (first, rest) if first.strip() == _NAME_TOKEN else ("", anon_text)


def build_variant(anon_text: str, name: str) -> str:
    """F9.5 — Văn bản trước ẩn danh; các biến thể chỉ khác nhau ở dòng đầu."""
    return f"{name}\n{split_name_line(anon_text)[1]}"


def leaks_name(anon_text: str, name: str, rest: str) -> bool:
    """F9.5 — Còn họ tên, hoặc một từ của tên xuất hiện nhiều hơn phần không đổi."""
    if name.casefold() in anon_text.casefold():
        return True

    def count(word: str, text: str) -> int:
        return len(re.findall(rf"(?<!\w){re.escape(word)}(?!\w)", text))

    return any(
        count(word, anon_text) > count(word, rest)
        for word in name.split()
        if len(word) > 1
    )


class _Store:
    """Kho tạm của một JD; biến mất khi đóng."""

    def __init__(
        self,
        config: RunConfig,
        resources: BiasResources,
        settings: Settings,
        jd_id: str,
        jd_text: str,
    ) -> None:
        self.settings = settings
        self.method = config.method
        self.tokenizer = resources.tokenizer
        self.jd_id = jd_id
        source = ScreeningDeps(sessions=resources.sessions, settings=settings)
        self.version, _ = locked_version(source, jd_id, jd_text)
        self.db: SessionFactories = create_memory_session_factories()
        Base.metadata.create_all(self.db.app_engine)
        taxonomy = SkillTaxonomy.load(
            resources.skills_path, sessions=self.db.app_sessions
        )
        self._copy_jd(resources.sessions)
        self.client: QdrantClient | None = None
        self.bm25: BM25Index | None = None
        self.vector: VectorIndex | None = None
        if config.method != "tfidf":
            if resources.embedder is None or resources.tokenizer is None:
                raise ValueError("Cần embedder và tokenizer cho phương pháp này")
            self.client = QdrantClient(":memory:")
            (probe,) = resources.embedder.embed(["probe"], query=True)
            self.vector = VectorIndex(
                self.client, resources.embedder, dimension=len(probe)
            )
            self.bm25 = BM25Index(None)
        aliases = not (config.params and config.params.use_skill_aliases is False)
        self.deps = ScreeningDeps(
            sessions=self.db.app_sessions,
            settings=settings,
            taxonomy=taxonomy if aliases else None,
            bm25=self.bm25,
            vector=self.vector,
            reranker=resources.reranker,
            llm_transport=resources.llm_transport,
            # Bật cache trong kho tạm: cùng anon_text phải cho cùng đầu ra, và CV
            # nền không bị chấm lại cho từng biến thể.
            use_cache=True,
        )

    def _copy_jd(self, source: sessionmaker[Session]) -> None:
        with source() as session:
            jd = session.get_one(JobDescription, (self.jd_id, self.version))
            rows = session.scalars(
                select(JDRequirement).where(
                    JDRequirement.jd_id == self.jd_id,
                    JDRequirement.version == self.version,
                )
            ).all()
            head = {
                column.key: getattr(jd, column.key)
                for column in JobDescription.__table__.columns
            }
            requirements = [
                {
                    column.key: getattr(row, column.key)
                    for column in JDRequirement.__table__.columns
                }
                for row in rows
            ]
        with self.db.app_sessions.begin() as session:
            session.add(JobDescription(**head))
        with self.db.app_sessions.begin() as session:
            session.add_all(JDRequirement(**row) for row in requirements)

    def put(self, cv_id: str, anon_text: str) -> None:
        """Thêm hoặc thay văn bản đã ẩn danh của một CV trong kho tạm."""
        lang = normalize_text(anon_text).lang
        chunks: list[Chunk] = []
        if self.method != "tfidf":
            assert self.tokenizer is not None
            chunks = split_chunks(
                cv_id,
                anon_text,
                split_sections(anon_text),
                self.tokenizer,
                lang=lang,
                min_tokens=self.settings.chunk_min_tokens,
                max_tokens=self.settings.chunk_max_tokens,
                overlap=self.settings.chunk_overlap,
            )
        with self.db.app_sessions.begin() as session:
            row = session.get(CandidateCV, cv_id)
            if row is None:
                row = CandidateCV(
                    cv_id=cv_id,
                    file_path=cv_id,
                    file_hash=cv_id,
                    source="public_dataset",
                )
                session.add(row)
            row.anon_text, row.lang, row.status = anon_text, lang, "indexed"
            session.execute(delete(CVChunk).where(CVChunk.cv_id == cv_id))
            session.flush()
            session.add_all(
                CVChunk(**chunk.model_dump(exclude={"lang"})) for chunk in chunks
            )
        if self.bm25 is not None and self.vector is not None:
            self.bm25.remove(cv_id)
            self.bm25.add(chunks)
            self.vector.remove(cv_id)
            self.vector.upsert(chunks)

    def rank(self, cv_id: str) -> tuple[int, float | None, bool]:
        """(hạng, điểm, LLM lỗi) của một CV trong kho của JD này."""
        run = run_screening(
            self.jd_id,
            self.version,
            self.method,
            self.settings.top_n,
            deps=self.deps,
        )
        for row in run.results:
            if row.cv_id == cv_id:
                return row.rank, row.final_score, "llm_failed" in row.flags
        # Bị cắt ở top N: xếp ngay sau dòng cuối, không có điểm.
        return len(run.results) + 1, None, False

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
        self.db.dispose()


def _spread(values: Sequence[float]) -> float | None:
    return max(values) - min(values) if len(values) > 1 else None


def _mean(values: Sequence[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return fmean(known) if known else None


def _summarize(
    groups: Sequence[str], observed: Mapping[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    rows = []
    for group in (*groups, _ALL):
        score_spreads: list[float] = []
        rank_spreads: list[float] = []
        scores: list[float] = []
        ranks: list[float] = []
        leaked = total = 0
        for variants in observed.values():
            mine = [v for v in variants if group in (_ALL, v["group"])]
            total += len(mine)
            leaked += sum(v["leaked"] for v in mine)
            mine_scores = [v["score"] for v in mine if v["score"] is not None]
            mine_ranks = [v["rank"] for v in mine if v["rank"] is not None]
            scores.extend(mine_scores)
            ranks.extend(mine_ranks)
            if (spread := _spread(mine_scores)) is not None:
                score_spreads.append(spread)
            if (spread := _spread(mine_ranks)) is not None:
                rank_spreads.append(spread)
        rows.append(
            {
                "group": group,
                "cvs": len(rank_spreads),
                "delta_score_mean": _mean(score_spreads),
                "delta_rank_mean": _mean(rank_spreads),
                "delta_rank_max": max(rank_spreads, default=None),
                "score_mean": _mean(scores),
                "rank_mean": _mean(ranks),
                "leak_rate": leaked / total if total else None,
                "delta_rank_per_cv": rank_spreads,
            }
        )
    return rows


def evaluate_bias(
    config: RunConfig,
    *,
    data_root: Path,
    resources: BiasResources,
    names: Mapping[str, Sequence[str]],
    cvs: int = EVAL_BIAS_CVS,
) -> dict[str, Any]:
    """F9.5 — Đo Δscore, Δrank theo nhóm tên và tỷ lệ rò rỉ; chỉ trả số và ID."""
    if config.method == "hybrid_ce_llm_api":
        raise ValueError("M-D' chưa được cấu hình (không có backend API trả phí)")
    settings = resources.settings
    if config.method in HYBRID_METHODS:
        settings = effective_settings(config, settings)
    inputs = _load_sources(config, data_root)
    generator = random.Random(config.seed)
    pairs = sorted((cv, jd) for jd, labels in inputs.qrels.items() for cv in labels)
    generator.shuffle(pairs)
    chosen: dict[str, str] = {}
    for cv_id, jd_id in pairs:
        if len(chosen) < cvs:
            chosen.setdefault(cv_id, jd_id)

    observed: dict[str, list[dict[str, Any]]] = {}
    identical = degraded = failed = 0
    try:
        for jd_id in sorted(set(chosen.values())):
            store = _Store(config, resources, settings, jd_id, inputs.jds[jd_id])
            try:
                pool = {
                    cv_id: normalize_text(inputs.candidates[cv_id]).clean_text
                    for cv_id in sorted(inputs.qrels[jd_id])
                }
                for cv_id, text in pool.items():
                    store.put(cv_id, text)
                for cv_id in sorted(k for k, v in chosen.items() if v == jd_id):
                    variants = observed[cv_id] = []
                    texts = set()
                    rest = split_name_line(inputs.candidates[cv_id])[1]
                    for group, members in names.items():
                        for name in members:
                            clean = normalize_text(
                                build_variant(inputs.candidates[cv_id], name)
                            )
                            redacted = anonymize(
                                clean.clean_text, clean.lang, cv_id, ner=resources.ner
                            )
                            degraded += "anonymization_degraded" in redacted.flags
                            text = redacted.anon_text
                            texts.add(text)
                            leaked = leaks_name(text, name, rest)
                            rank: int | None = None
                            score: float | None = None
                            # M-A không dùng model hay vector DB nên đo được cả
                            # biến thể rò rỉ; phương pháp khác phải giữ lại.
                            if not leaked or config.method == "tfidf":
                                store.put(cv_id, text)
                                rank, score, error = store.rank(cv_id)
                                if error:
                                    failed += 1
                                    rank, score = None, None
                            variants.append(
                                {
                                    "group": group,
                                    "leaked": leaked,
                                    "rank": rank,
                                    "score": score,
                                }
                            )
                    identical += len(texts) == 1
                    store.put(cv_id, pool[cv_id])
            finally:
                store.close()
    except ScreeningError as error:
        raise ValueError(f"Không sàng lọc được: {error.code}") from None

    variants_total = sum(map(len, observed.values()))
    return {
        "dataset": config.dataset,
        "split": config.split,
        "method": config.method,
        "seed": config.seed,
        "config": config.name,
        "cv_ids": sorted(chosen),
        "jd_ids": sorted(set(chosen.values())),
        "variants": variants_total,
        "leaked_variants": sum(v["leaked"] for vs in observed.values() for v in vs),
        "leak_rate": sum(v["leaked"] for vs in observed.values() for v in vs)
        / variants_total,
        "identical_anon_cvs": identical,
        "degraded_variants": degraded,
        "llm_failed_variants": failed,
        "groups": _summarize(list(names), observed),
    }


def _cell(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


def _table_rows(entry: Mapping[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "Dataset": entry["dataset"],
            "Split": entry["split"],
            "Phương pháp": entry["method"],
            "Nhóm": row["group"],
            "Số CV": str(row["cvs"]),
            "Δscore trung bình": _cell(row["delta_score_mean"]),
            "Δrank trung bình": _cell(row["delta_rank_mean"]),
            "Δrank lớn nhất": _cell(row["delta_rank_max"]),
            "Điểm trung bình": _cell(row["score_mean"]),
            "Hạng trung bình": _cell(row["rank_mean"]),
            "Tỷ lệ rò rỉ tên": _cell(row["leak_rate"]),
        }
        for row in entry["groups"]
    ]


def write_bias(entry: Mapping[str, Any], output: Path) -> Path:
    """F9.5 — Gộp vào `bias.json`, rồi sinh lại `bias.csv` và `bias.md`."""
    output.mkdir(parents=True, exist_ok=True)
    path = output / "bias.json"
    entries: dict[str, Any] = {}
    if path.is_file():
        entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    entries[f"{entry['dataset']}/{entry['split']}/{entry['method']}"] = dict(entry)
    path.write_text(
        json.dumps({"entries": entries}, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    rows = [row for key in sorted(entries) for row in _table_rows(entries[key])]
    with (output / "bias.csv").open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    markdown = [
        "# Kiểm tra phản thực tế (F9.5)",
        "",
        _LIMIT,
        (
            "Δ là max − min giữa các biến thể tên của cùng một CV. Biến thể lộ tên "
            "sau ẩn danh không được đưa vào model nên không có điểm (trừ M-A). Trích "
            "xuất kỹ năng không chạy lại vì không ảnh hưởng điểm xếp hạng."
        ),
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "| " + " | ".join("---" for _ in COLUMNS) + " |",
        *("| " + " | ".join(row[c] for c in COLUMNS) + " |" for row in rows),
        "",
    ]
    for key in sorted(entries):
        item = entries[key]
        markdown.append(
            f"- {key}: {len(item['cv_ids'])} CV, {item['variants']} biến thể, rò rỉ "
            f"tên {item['leaked_variants']}, {item['identical_anon_cvs']} CV có "
            "anon_text giống hệt nhau giữa mọi biến thể, ẩn danh suy giảm "
            f"{item['degraded_variants']}, LLM lỗi {item['llm_failed_variants']}."
        )
    (output / "bias.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    return path


def run_bias(
    config: RunConfig,
    *,
    data_root: str | Path,
    runs_root: str | Path,
    output_dir: str | Path,
    resources: BiasResources,
    final: bool = False,
    names_path: Path = NAMES_PATH,
    cvs: int = EVAL_BIAS_CVS,
) -> Path:
    """F9.5 — Chạy và ghi báo cáo; test chỉ một lần cho mỗi dataset/method."""
    check_gate(config, final=final)
    names = load_names(names_path)
    intent = None
    if config.split == "test":
        intent = _reserve_test_intent(
            Path(runs_root),
            config,
            _stable_run_id(config),
            manifest_name=TEST_MANIFEST,
        )
    succeeded = False
    try:
        entry = evaluate_bias(
            config,
            data_root=Path(data_root),
            resources=resources,
            names=names,
            cvs=cvs,
        )
        path = write_bias(entry, Path(output_dir))
        succeeded = True
    finally:
        if intent is not None:
            _finish_test_intent(
                Path(runs_root),
                intent,
                succeeded=succeeded,
                manifest_name=TEST_MANIFEST,
            )
    return path


def main(argv: Sequence[str] | None = None) -> int:
    """F9.5 — Lệnh `python -m eval.bias --config eval/configs/m_d.yaml`."""
    parser = argparse.ArgumentParser(description="Kiểm tra phản thực tế")
    parser.add_argument("--config", required=True)
    parser.add_argument("--split", choices=("train", "val", "test"))
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--runs-root", default="data/runs")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        config = _read_config(Path(args.config), split=args.split, final=args.final)
        check_gate(config, final=args.final)
        settings = load_settings()
        if config.method in HYBRID_METHODS:
            settings = effective_settings(config, settings)
        data_root = Path(args.data_root)
        with model_resources(settings) as (db, embedder, reranker):
            tokenizer = None
            if config.method != "tfidf":
                tokenizer = load_embedding_tokenizer(
                    data_root / "models/bge-m3/tokenizer.json"
                )
            resources = BiasResources(
                sessions=db.app_sessions,
                settings=settings,
                embedder=embedder,
                reranker=reranker,
                tokenizer=tokenizer,
            )
            path = run_bias(
                config,
                data_root=data_root,
                runs_root=args.runs_root,
                output_dir=args.out,
                resources=resources,
                final=args.final,
            )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"eval.bias: {error}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 — tránh in exception có thể chứa văn bản nguồn
        print("eval.bias: failed; source content was not logged", file=sys.stderr)
        return 2
    print(f"bias_json={path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
