"""EXT-OCR — Đo ảnh hưởng của OCR: CER/WER, F1 kỹ năng, |Δrank| và nDCG@10.

Mỗi CV val có lớp chữ được dàn trang, chụp thành PDF chỉ có ảnh rồi đọc lại bằng
OCR. Dữ liệu đã ẩn danh; kỹ năng trích bằng luật (F2.6) và xếp hạng bằng M-A nên
không gọi LLM hay model nào.
"""

import argparse
import html
import random
import sys
import tempfile
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from io import BytesIO
from multiprocessing import get_context
from pathlib import Path
from statistics import mean

import pymupdf
from pydantic import BaseModel
from rapidfuzz.distance import Levenshtein

from core.config import EVAL_OCR_CVS, load_settings
from core.extraction.rules import extract_by_rules
from core.ingestion.normalize import normalize_text
from core.ingestion.ocr import OCREngine, build_ocr
from core.ingestion.sections import split_sections
from core.retrieval.tfidf import rank_tfidf
from core.schemas import RunConfig
from core.skills.taxonomy import SkillTaxonomy
from eval.metrics import evaluate_rankings
from eval.run import _load_sources, _read_config

_PAGE = pymupdf.paper_rect("a4")
_MARGIN = 48


class OCRRobustness(BaseModel):
    """EXT-OCR — Chỉ số tổng hợp; không có văn bản CV hay JD."""

    split: str
    seed: int
    cvs: int
    pages: int
    engine: str
    scan_dpi: int
    mean_confidence: float
    cer: float
    wer: float
    skill_precision: float
    skill_recall: float
    skill_f1: float
    ranking_method: str
    ranked_pairs: int
    mean_abs_delta_rank: float
    jds: int
    ndcg_original: float
    ndcg_ocr: float


def scan_pdf(text: str, *, dpi: int) -> tuple[bytes, int]:
    """EXT-OCR — Dàn trang văn bản rồi chụp thành PDF chỉ có ảnh; trả cả số trang."""
    body = "".join(
        f"<p style='margin:0'>{html.escape(line) or '&nbsp;'}</p>"
        for line in text.split("\n")
    )
    story = pymupdf.Story(f"<div style='font-size:11px'>{body}</div>")
    buffer = BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    area = _PAGE + (_MARGIN, _MARGIN, -_MARGIN, -_MARGIN)
    more = 1
    while more:
        device = writer.begin_page(_PAGE)
        more, _ = story.place(area)
        story.draw(device)
        writer.end_page()
    writer.close()
    with (
        pymupdf.open(stream=buffer.getvalue(), filetype="pdf") as source,
        pymupdf.open() as scanned,
    ):
        for page in source:
            image = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).tobytes("png")
            target = scanned.new_page(width=_PAGE.width, height=_PAGE.height)
            target.insert_image(target.rect, stream=image)
        return scanned.tobytes(deflate=True), source.page_count


def error_rates(pairs: Sequence[tuple[str, str]]) -> tuple[float, float]:
    """EXT-OCR — CER và WER gộp theo tổng độ dài bản gốc; bỏ qua cách ngắt dòng."""
    char_edits = chars = word_edits = words = 0
    for original, read in pairs:
        gold, found = original.split(), read.split()
        gold_text, found_text = " ".join(gold), " ".join(found)
        char_edits += Levenshtein.distance(gold_text, found_text)
        chars += len(gold_text)
        word_edits += Levenshtein.distance(gold, found)
        words += len(gold)
    if not chars:
        raise ValueError("Không có văn bản gốc để so sánh")
    return char_edits / chars, word_edits / words


def skill_scores(pairs: Sequence[tuple[set[str], set[str]]]) -> tuple[float, ...]:
    """EXT-OCR — P/R/F1 gộp (micro) của kỹ năng, lấy bản gốc làm chuẩn."""
    hits = sum(len(gold & found) for gold, found in pairs)
    found_total = sum(len(found) for _, found in pairs)
    gold_total = sum(len(gold) for gold, _ in pairs)
    precision = hits / found_total if found_total else 0.0
    recall = hits / gold_total if gold_total else 0.0
    both = precision + recall
    return precision, recall, 2 * precision * recall / both if both else 0.0


def _skills(cv_id: str, text: str, taxonomy: SkillTaxonomy) -> set[str]:
    data = extract_by_rules(cv_id, text, split_sections(text), taxonomy=taxonomy)
    return {item.skill_id for item in data.skills if item.skill_id is not None}


def _ranked_ids(task: tuple[str, dict[str, str]]) -> list[str]:
    return [row.cv_id for row in rank_tfidf(*task, run_id="ocr")]


def _rankings(
    jds: Mapping[str, str],
    qrels: Mapping[str, Mapping[str, int]],
    versions: Sequence[Mapping[str, str]],
    workers: int,
) -> list[dict[str, list[str]]]:
    """Xếp hạng mọi JD với từng phiên bản văn bản; tách từ chạy ở tiến trình riêng."""
    tasks = [
        (text, {cv: texts[cv] for cv in qrels[jd_id]})
        for texts in versions
        for jd_id, text in jds.items()
    ]
    if workers == 1:
        ranked = [_ranked_ids(task) for task in tasks]
    else:
        # spawn: không sao chép khóa của các luồng OCR đã chạy trước đó.
        with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
            ranked = list(pool.map(_ranked_ids, tasks, chunksize=4))
    size = len(jds)
    return [
        dict(zip(jds, ranked[start : start + size], strict=True))
        for start in range(0, len(ranked), size)
    ]


def measure_ocr_robustness(
    config: RunConfig,
    *,
    data_root: str | Path,
    engine: OCREngine,
    taxonomy: SkillTaxonomy,
    cvs: int = EVAL_OCR_CVS,
    scan_dpi: int = 200,
    workers: int = 6,
) -> OCRRobustness:
    """EXT-OCR — Đọc lại `cvs` CV từ ảnh rồi so với bản gốc (AC-OCR.2)."""
    if config.split == "test":
        raise ValueError("Không đo OCR trên test")
    if cvs < 1:
        raise ValueError("Cần ít nhất 1 CV")
    inputs = _load_sources(config, Path(data_root))
    texts = {
        cv_id: normalize_text(text).clean_text
        for cv_id, text in inputs.candidates.items()
    }
    ids = sorted(texts)
    chosen = sorted(random.Random(config.seed).sample(ids, min(cvs, len(ids))))

    # PyMuPDF không an toàn đa luồng nên tạo ảnh tuần tự, chỉ OCR chạy song song.
    with tempfile.TemporaryDirectory() as folder:
        paths: list[Path] = []
        pages = 0
        for cv_id in chosen:
            content, count = scan_pdf(texts[cv_id], dpi=scan_dpi)
            pages += count
            paths.append(Path(folder) / f"{cv_id}.pdf")
            paths[-1].write_bytes(content)
        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(engine.read, paths))
    read = {
        cv_id: normalize_text(result.parsed.raw_text).clean_text
        for cv_id, result in zip(chosen, results, strict=True)
    }

    cer, wer = error_rates([(texts[cv], read[cv]) for cv in chosen])
    precision, recall, f1 = skill_scores(
        [
            (_skills(cv, texts[cv], taxonomy), _skills(cv, read[cv], taxonomy))
            for cv in chosen
        ]
    )
    # Chỉ các JD có ít nhất một CV được đọc lại mới có thể đổi thứ hạng.
    jds = {
        jd_id: text
        for jd_id, text in inputs.jds.items()
        if not read.keys().isdisjoint(inputs.qrels[jd_id])
    }
    qrels = {jd_id: inputs.qrels[jd_id] for jd_id in jds}
    before, after = _rankings(jds, qrels, [texts, {**texts, **read}], workers)
    deltas = [
        abs(before[jd_id].index(cv) - after[jd_id].index(cv))
        for jd_id in jds
        for cv in chosen
        if cv in qrels[jd_id]
    ]
    scores = [
        evaluate_rankings(qrels, ranks, dataset=config.dataset).ndcg or 0.0
        for ranks in (before, after)
    ]
    return OCRRobustness(
        split=config.split,
        seed=config.seed,
        cvs=len(chosen),
        pages=pages,
        engine=results[0].engine,
        scan_dpi=scan_dpi,
        mean_confidence=round(mean(row.mean_confidence for row in results), 2),
        cer=cer,
        wer=wer,
        skill_precision=precision,
        skill_recall=recall,
        skill_f1=f1,
        ranking_method="tfidf",
        ranked_pairs=len(deltas),
        mean_abs_delta_rank=mean(deltas),
        jds=len(jds),
        ndcg_original=scores[0],
        ndcg_ocr=scores[1],
    )


def format_report(report: OCRRobustness) -> str:
    """EXT-OCR — Ba nhóm chỉ số của AC-OCR.2."""
    source = (
        f"{report.cvs} CV {report.split}, {report.pages} trang ảnh "
        f"{report.scan_dpi} DPI, {report.engine}, "
        f"độ tin cậy trung bình {report.mean_confidence:.1f}"
    )
    text = f"1. Văn bản: CER {report.cer:.2%}, WER {report.wer:.2%}"
    skills = (
        f"2. Kỹ năng (luật): P {report.skill_precision:.4f}, "
        f"R {report.skill_recall:.4f}, F1 {report.skill_f1:.4f}"
    )
    ranking = (
        f"3. Xếp hạng ({report.ranking_method}, {report.jds} JD, "
        f"{report.ranked_pairs} cặp): |Δrank| trung bình "
        f"{report.mean_abs_delta_rank:.3f}, nDCG@10 "
        f"{report.ndcg_original:.4f} → {report.ndcg_ocr:.4f}"
    )
    return f"{source}\n{text}\n{skills}\n{ranking}"


def main(argv: Sequence[str] | None = None, *, engine: OCREngine | None = None) -> int:
    """EXT-OCR — `python -m eval.ocr_robustness --config eval/configs/m_a.yaml`."""
    parser = argparse.ArgumentParser(description="Đo ảnh hưởng của OCR (EXT-OCR)")
    parser.add_argument("--config", default="eval/configs/m_a.yaml")
    parser.add_argument("--split", choices=("train", "val"), default="val")
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--skills", default="data/skills/skills.yaml")
    parser.add_argument("--cvs", type=int, default=EVAL_OCR_CVS)
    parser.add_argument("--scan-dpi", type=int, default=200)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--out", help="ghi thêm kết quả JSON vào file này")
    args = parser.parse_args(argv)
    try:
        config = _read_config(Path(args.config), split=args.split, final=False)
        engine = engine or build_ocr(load_settings())
        if engine is None:
            raise ValueError("cần đặt OCR_ENGINE=tesseract")
        report = measure_ocr_robustness(
            config,
            data_root=args.data_root,
            engine=engine,
            taxonomy=SkillTaxonomy.load(args.skills),
            cvs=args.cvs,
            scan_dpi=args.scan_dpi,
            workers=args.workers,
        )
        if args.out:
            output = Path(args.out)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(report.model_dump_json(indent=2) + "\n", "utf-8")
    except (OSError, ValueError) as error:
        print(f"eval.ocr_robustness: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 — chỉ in mã lỗi, không in nội dung CV.
        code = getattr(error, "code", "failed")
        print(f"eval.ocr_robustness: {code}", file=sys.stderr)
        return 2
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
