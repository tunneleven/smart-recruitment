"""T66 — API FastAPI thật với model giả: không Ollama, không Qdrant server, không mạng.

Mọi phần còn lại (ingestion, ẩn danh, SQLite, Qdrant trong bộ nhớ, router, job) là
mã thật. Chạy tay: `python -m tests.e2e.fake_stack --port 8765 --workdir <thư mục>`.
"""

import argparse
import json
import re
import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from typing import Any

import httpx
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from qdrant_client import QdrantClient
from tokenizers import Tokenizer, models, pre_tokenizers

from api.main import create_app
from api.routers.qa import get_qa_deps
from api.routers.screenings import get_screening_deps
from core.config import Settings
from core.db.models import Base
from core.db.pii_models import PIIBase
from core.db.session import create_session_factories
from core.ingestion.bm25_index import BM25Index
from core.ingestion.pipeline import build_ingestion_pipeline
from core.ingestion.vector_index import VectorIndex
from core.llm.client import CompletionResponse
from core.skills.taxonomy import DEFAULT_SKILLS_PATH
from tests.fakes import FakeCrossEncoder, FakeEmbedding

FAKE_MODEL = "fake-llm"
# Kỹ năng model giả nhận ra: tên hiển thị -> mẫu tìm trong văn bản.
_SKILLS = {
    name: re.compile(rf"(?<!\w){re.escape(name)}(?![\w])", re.IGNORECASE)
    for name in (
        "Python",
        "Django",
        "FastAPI",
        "Flask",
        "PostgreSQL",
        "MySQL",
        "Docker",
        "Kubernetes",
        "RESTful API",
        "React",
        "TypeScript",
        "Jest",
        "Java",
        "Airflow",
        "COBOL",
    )
}
_WORDS = {
    "đại học": re.compile(r"đại học|university|institute", re.IGNORECASE),
    "tiếng anh": re.compile(r"tiếng anh|english", re.IGNORECASE),
}
_JOB_LINE = re.compile(
    r"^(?P<title>[^-–•\n][^\n]*?) [-–] [^\n]*?(?P<start>\d{2}/\d{4}) [-–] "
    r"(?P<end>nay|present|\d{2}/\d{4})\s*$",
    re.MULTILINE,
)


def _skills_in(text: str) -> list[str]:
    return [name for name, pattern in _SKILLS.items() if pattern.search(text)]


def _month(value: str) -> str:
    if value in ("nay", "present"):
        return "present"
    month, year = value.split("/")
    return f"{year}-{month}"


def _block(text: str, tag: str) -> str:
    found = re.search(rf"<{tag}>\n?(.*?)\n?</{tag}>", text, re.DOTALL)
    return found[1] if found else ""


class FakeModels:
    """Model giả đọc chính prompt nhận được và trả JSON tất định."""

    def complete(
        self,
        *,
        prompt_id: str,
        system: str,
        user: str,
        model: str,
        json_schema: dict[str, Any],
    ) -> CompletionResponse:
        """F2.2 — Chọn câu trả lời theo prompt; không log nội dung."""
        body: dict[str, Any]
        if prompt_id == "extract_cv":
            body = self._extract(user)
        elif prompt_id == "jd_analysis":
            body = self._analyze(_block(user, "jd"))
        elif prompt_id == "rerank":
            body = self._rerank(user)
        elif prompt_id == "summary":
            body = self._summary(user)
        elif prompt_id == "qa_rewrite":
            asked = re.search(r"<question>(.*?)</question>\s*$", user, re.DOTALL)
            body = {"question": asked[1] if asked else ""}
        elif "<context>" in user:
            body = self._answer(_block(user, "question"), _block(user, "context"))
        else:
            body = self._parse_question(_block(user, "question"))
        return CompletionResponse(
            content=json.dumps(body, ensure_ascii=False), model=FAKE_MODEL
        )

    def _extract(self, user: str) -> dict[str, Any]:
        cv_id = re.search(r"^cv_id: (cv_[0-9a-f]{8})$", user, re.MULTILINE)
        text = _block(user, "cv")
        return {
            "cv_id": cv_id[1] if cv_id else "",
            "skills": _skills_in(text),
            "experiences": [
                {
                    "title": job["title"],
                    "start": _month(job["start"]),
                    "end": _month(job["end"]),
                    "skills_used": [],
                    "evidence": job[0].strip(),
                }
                for job in _JOB_LINE.finditer(text)
            ],
            "education": [],
            "certifications": [],
            "languages": [],
            "projects": [],
        }

    def _analyze(self, jd: str) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        priority = None
        for line in jd.splitlines():
            line = line.strip()
            if line.casefold() in ("yêu cầu", "requirements"):
                priority = "must"
            elif line.casefold() in ("ưu tiên", "nice to have"):
                priority = "nice"
            elif not line.startswith("- "):
                priority = None
            elif priority:
                quote = line.removeprefix("- ")
                years = re.search(r"(\d+) (?:năm|years)", quote)
                rows.append(
                    {
                        "req_id": f"r{len(rows) + 1}",
                        "type": "skill" if _skills_in(quote) else "other",
                        "text": quote.rstrip("."),
                        "source_quote": quote,
                        "min_years": float(years[1]) if years else None,
                        "priority": priority,
                    }
                )
        return {"requirements": rows}

    def _rerank(self, user: str) -> dict[str, Any]:
        requirements = json.loads(_block(user, "requirements"))
        lines: list[tuple[str, str]] = []
        chunk_id = ""
        for line in _block(user, "cv").splitlines():
            header = re.match(r"\[(cv_[0-9a-f]{8}#\d+)\] ?", line)
            if header:
                chunk_id, line = header[1], line[header.end() :]
            if len(line.strip()) >= 8:
                lines.append((chunk_id, line.strip().removeprefix("- ")))
        rows = []
        for requirement in requirements:
            text = requirement["text"]
            patterns = [_SKILLS[name] for name in _skills_in(text)]
            patterns += [p for key, p in _WORDS.items() if key in text.casefold()]
            hit = next(
                (
                    (chunk, line)
                    for chunk, line in lines
                    if any(p.search(line) for p in patterns)
                ),
                None,
            )
            rows.append(
                {
                    "req_id": requirement["req_id"],
                    "score": 3 if hit else 0,
                    "status": "met" if hit else "missing",
                    "evidence": [{"chunk_id": hit[0], "quote": hit[1]}] if hit else [],
                    "reason": "Có dòng liên quan." if hit else "Không thấy trong CV.",
                }
            )
        return {"requirements": rows}

    def _summary(self, user: str) -> dict[str, Any]:
        def names(tag: str) -> str:
            found = [
                line.removeprefix("- ").split(": ")[0]
                for line in _block(user, tag).splitlines()
                if line.startswith("- ")
            ]
            return "; ".join(found[:2])

        parts = []
        if have := names("verified"):
            parts.append(f"Có bằng chứng cho: {have}.")
        if lack := names("missing"):
            parts.append(f"Chưa thấy trong CV: {lack}.")
        return {"summary": " ".join(parts) or "Chưa có ý nào được xác minh."}

    def _parse_question(self, question: str) -> dict[str, Any]:
        filters: dict[str, Any] = {}
        if skills := _skills_in(question):
            filters["skill_names"] = skills
        if years := re.search(r"(\d+) năm", question):
            filters["min_total_years"] = float(years[1])
        return {"query": question, "filters": filters}

    def _answer(self, question: str, context: str) -> dict[str, Any]:
        wanted = [_SKILLS[name] for name in _skills_in(question)]
        claims: list[dict[str, Any]] = []
        seen: set[str] = set()
        cv_id = chunk_id = ""
        for line in context.splitlines():
            header = re.match(r"\[(cv_[0-9a-f]{8}):([^\]]+)\] ?", line)
            if header:
                cv_id, chunk_id, line = header[1], header[2], line[header.end() :]
            quote = line.strip().removeprefix("- ")
            if cv_id in seen or not any(p.search(quote) for p in wanted):
                continue
            seen.add(cv_id)
            claims.append(
                {
                    "text": f"{cv_id} có nêu nội dung liên quan đến câu hỏi.",
                    "quote": quote,
                    "sources": [{"cv_id": cv_id, "chunk_id": chunk_id}],
                }
            )
        return {"claims": claims[:3]}


class _Embedder:
    def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        return FakeEmbedding(64).encode(texts)


def build_app(workdir: Path) -> FastAPI:
    """T66 — App thật, mọi kho nằm trong `workdir`; không đọc `.env`."""
    workdir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        pii_key=Fernet.generate_key().decode(),
        llm_mode="local",
        llm_model=FAKE_MODEL,
        embed_model="BAAI/bge-m3",
        vector_db="qdrant",
        rerank_url=None,
        db_url=f"sqlite:///{workdir / 'app.db'}",
        pii_db_url=f"sqlite:///{workdir / 'pii.db'}",
    )
    db = create_session_factories(settings.db_url, settings.pii_db_url)
    Base.metadata.create_all(db.app_engine)
    PIIBase.metadata.create_all(db.pii_engine)
    skills = workdir / "skills.yaml"
    copyfile(DEFAULT_SKILLS_PATH, skills)
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    fake = FakeModels()

    def probe(url: str) -> httpx.Response:
        names = [{"name": FAKE_MODEL}, {"name": "bge-m3:latest"}]
        return httpx.Response(200, json={"models": names})

    # data_dir trống nên app không tự nối Qdrant hay Ollama.
    app = create_app(settings, db, probe, skills_path=skills, data_dir=workdir)
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncIterator[None]:
        async with original(api):
            api.state.ingestion = build_ingestion_pipeline(
                db=db,
                settings=settings,
                raw_dir=workdir / "raw",
                tokenizer=tokenizer,
                bm25_index=BM25Index(workdir / "bm25.json"),
                vector_index=VectorIndex(
                    QdrantClient(":memory:"), _Embedder(), dimension=64
                ),
                taxonomy=api.state.skill_taxonomy,
                llm_transport=fake,
                ner=lambda text, lang: [],
            )
            api.state.reranker = FakeCrossEncoder()
            api.state.jd_completion_transport = fake
            try:
                yield
            finally:
                db.dispose()

    app.router.lifespan_context = lifespan

    def screening_deps(request: Request) -> Any:
        return replace(get_screening_deps(request), llm_transport=fake)

    def qa_deps(request: Request) -> Any:
        return replace(get_qa_deps(request), llm_transport=fake)

    app.dependency_overrides[get_screening_deps] = screening_deps
    app.dependency_overrides[get_qa_deps] = qa_deps
    return app


@contextmanager
def serve(workdir: Path) -> Iterator[str]:
    """T66 — Chạy app trên cổng loopback trống; trả base URL (`.../api/v1`)."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(
        uvicorn.Config(build_app(workdir), log_level="warning", access_log=False)
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]}, daemon=True
    )
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("API giả không khởi động được")
            time.sleep(0.01)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/api/v1"
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        listener.close()


def main() -> None:
    """T66 — Chạy API giả cho việc xem tay giao diện."""
    parser = argparse.ArgumentParser(description="API thật với model giả.")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    args = parser.parse_args()
    uvicorn.run(build_app(args.workdir), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
