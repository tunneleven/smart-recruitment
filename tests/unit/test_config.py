"""Kiểm tra cấu hình T01 mà không cần dịch vụ hoặc khóa thật."""

import logging
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import load_settings

_DEFAULTS = {
    "llm_mode": "local",
    "llm_model": "qwen3:4b",
    "ollama_url": "http://localhost:11434",
    "llm_api_model": None,
    "embed_model": "BAAI/bge-m3",
    "rerank_model": "BAAI/bge-reranker-v2-m3",
    "rerank_url": None,
    "vector_db": "qdrant",
    "qdrant_url": "http://localhost:6333",
    "db_url": "sqlite:///data/app.db",
    "pii_db_url": "sqlite:///data/pii/pii.db",
    "max_file_mb": 5,
    "max_files_per_upload": 200,
    "ocr_engine": "none",
    "tesseract_cmd": "tesseract",
    "ocr_languages": "vie+eng",
    "ocr_dpi": 300,
    "ocr_max_pages": 10,
    "ocr_page_timeout_seconds": 60,
    "ocr_min_confidence": 60,
    "chunk_min_tokens": 200,
    "chunk_max_tokens": 400,
    "chunk_overlap": 0.15,
    "retrieve_top_chunks": 100,
    "rrf_k": 60,
    "top_n": 20,
    "top_n_llm": 20,
    "top_k": 10,
    "qa_top_chunks": 10,
    "qa_rerank_candidates": 50,
    "qa_max_chunks_per_cv": 3,
    "qa_skill_weight": 1.0,
    "qa_max_context_tokens": 2000,
    "llm_num_ctx": 8192,
    "llm_timeout_seconds": 240,
    "qa_person_max_tokens": 4500,
    "qa_judge_max_cvs": 40,
    "qa_judge_batch_size": 8,
    "qa_max_question_chars": 500,
    "qa_history_turns": 5,
    "qa_max_sessions": 100,
    "citation_fuzz_threshold": 90,
    "must_have_penalty": 0.7,
    "llm_max_retries": 2,
    "llm_rerank_permutations": 1,
    "rrf_bm25_weight": 1.0,
    "rrf_dense_weight": 1.0,
    "best_chunks_per_requirement": 3,
    "rerank_batch_size": 16,
    "llm_full_cv_max_tokens": 1500,
    "llm_rerank_max_cv_tokens": 2000,
    "screening_max_n": 50,
    "summary_language": "tiếng Việt",
    "summary_max_chars": 600,
    "feedback_note_max_chars": 2000,
    "compare_quote_max_chars": 160,
    "judge_model_a": None,
    "judge_model_b": None,
    "judge_model_c": None,
    "generator_model": None,
    "llm_budget_usd": None,
    "llm_api_price_in_per_mtok": None,
    "llm_api_price_out_per_mtok": None,
}


@pytest.fixture(autouse=True)
def isolated_config_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (*_DEFAULTS, "pii_key", "llm_api_key", "judge_api_key"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)


def test_f10_1_loads_documented_defaults_lazily(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PII_KEY", "fake-pii-key")

    settings = load_settings(env_file=None)

    assert settings.model_dump() == _DEFAULTS
    assert settings.pii_key.get_secret_value() == "fake-pii-key"


@pytest.fixture
def private_dotenv(tmp_path: Path) -> Path:
    env_file = tmp_path / ".env"
    env_file.touch(mode=0o600)
    env_file.write_text(
        'PII_KEY="fake-dotenv-pii"\n'
        "LLM_API_KEY=fake-dotenv-llm\n"
        "JUDGE_API_KEY=fake-dotenv-judge\n"
        "LLM_MODE=api\n"
        "LLM_MODEL=fixture-model\n"
        "LLM_BUDGET_USD=1.25\n",
        encoding="utf-8",
    )
    return env_file


def test_f10_1_reads_private_dotenv(
    private_dotenv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = load_settings(env_file=private_dotenv)
    assert settings == load_settings()
    assert settings.llm_mode == "api"
    assert settings.llm_model == "fixture-model"
    assert settings.llm_budget_usd == Decimal("1.25")
    assert settings.pii_key.get_secret_value() == "fake-dotenv-pii"
    monkeypatch.setenv("LLM_MODEL", "fixture-env-override")
    assert load_settings(env_file=private_dotenv).llm_model == "fixture-env-override"
    with pytest.raises(ValidationError, match="PII_KEY"):
        load_settings(env_file=None)


@pytest.mark.parametrize(
    "pii_key", [None, "", " \t\n"], ids=["missing", "blank", "spaces"]
)
def test_f10_1_rejects_missing_or_blank_pii_key(
    pii_key: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    if pii_key is not None:
        monkeypatch.setenv("PII_KEY", pii_key)
    with pytest.raises(ValidationError, match="PII_KEY"):
        load_settings(env_file=None)


def test_ac10_1_1_rejects_invalid_llm_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PII_KEY", "fake-pii-key")
    monkeypatch.setenv("LLM_MODE", "foo")
    with pytest.raises(ValidationError, match="LLM_MODE"):
        load_settings(env_file=None)


def test_ac10_1_3_public_serialization_omits_secrets(private_dotenv: Path) -> None:
    settings = load_settings(env_file=private_dotenv)
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "fake-dotenv-llm"
    assert settings.judge_api_key is not None
    assert settings.judge_api_key.get_secret_value() == "fake-dotenv-judge"

    public = settings.model_dump(mode="json")
    assert public["llm_budget_usd"] == "1.25"
    assert {"pii_key", "llm_api_key", "judge_api_key"}.isdisjoint(public)
    for output in (
        repr(settings),
        str(settings),
        settings.model_dump_json(),
        repr(public),
    ):
        assert "fake-dotenv-" not in output
        assert "pii_key" not in output
        assert "llm_api_key" not in output
        assert "judge_api_key" not in output


def test_ac10_1_3_errors_are_safe_to_log_or_serialize(
    private_dotenv: Path, caplog: pytest.LogCaptureFixture
) -> None:
    private_dotenv.write_text(
        "LLM_API_KEY=fake-dotenv-llm\nJUDGE_API_KEY=fake-dotenv-judge\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError) as exc:
        try:
            load_settings(env_file=private_dotenv)
        except ValidationError as error:
            logging.getLogger(__name__).exception(
                "Cấu hình không hợp lệ: %s", error.errors()
            )
            raise

    assert "PII_KEY" in caplog.text
    assert exc.value.errors()[0]["type"] == "missing"
    for output in (caplog.text, repr(exc.value), exc.value.json()):
        assert "fake-dotenv-" not in output
