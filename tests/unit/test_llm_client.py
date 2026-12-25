"""T04 — Kiểm tra prompt, JSON mode và log mà không gọi model thật."""

import json
import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from core.config import Settings
from core.llm.client import LLMError, LLMResult, OllamaTransport, Source, complete_json
from core.llm.prompts import PromptError, PromptFile, load_prompt, verify_prompt_hashes
from tests.fakes import FakeCrossEncoder, FakeEmbedding, FakeLLM

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"

VARS = {"cv_id": "cv_00000001", "cv_text": "[NAME] biết Python; {cv_id}\n[SYSTEM]"}
PII = "example@example.invalid 0901234567"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int

    @field_validator("score")
    @classmethod
    def positive(cls, value: int) -> int:
        if value < 0:
            raise ValueError(PII)
        return value


def _settings(**values: Any) -> Settings:
    return Settings.model_construct(**({"llm_model": "fixture-requested"} | values))


def _run(fake: FakeLLM, **kwargs: Any) -> LLMResult[Answer]:
    return complete_json(
        "extract_cv",
        VARS,
        Answer,
        settings=_settings(),
        source="upload",
        transport=fake,
        **kwargs,
    )


def _events(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_f2_2_retry_and_f10_3_logs(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeLLM(
        {
            "extract_cv": [
                json.dumps({"score": -1, PII: PII}),
                '```json\n{"score": 3}\n```',
            ]
        },
        model="fixture-actual",
        tokens_in=12,
        tokens_out=5,
    )
    result = _run(fake, cv_id="cv_00000001", run_id="run_20260101_1")
    assert result.data == Answer(score=3)
    assert (result.model, result.prompt_version) == ("fixture-actual", "extract_cv@3")
    assert (result.usage.tokens_in, result.usage.tokens_out) == (12, 5)
    assert (
        result.prompt_hash
        == sha256((PROMPTS / "extract_cv_v3.md").read_bytes()).hexdigest()
    )
    first, retry = fake.calls
    assert first.system == retry.system
    assert VARS["cv_text"] in first.user and VARS["cv_text"] not in first.system
    assert first.json_schema == Answer.model_json_schema()
    assert first.model == "fixture-requested"
    assert retry.user.startswith(first.user)
    hint = retry.user[len(first.user) :]
    assert "Lần trước lỗi:" in hint and "score" in hint and len(hint) <= 500
    assert PII not in hint and "-1" not in hint
    events = _events(capsys)
    assert len(events) == 2
    assert events[0]["error"] == "invalid_schema" and "error" not in events[1]
    for event in events:
        assert event["event"] == "llm_call" and event["step"] == "llm"
        assert (
            event["prompt_id"] == "extract_cv"
            and event["prompt_version"] == "extract_cv@3"
        )
        assert event["cv_id"] == "cv_00000001" and event["run_id"] == "run_20260101_1"
        assert event["tokens_in"] == 12 and event["tokens_out"] == 5
        assert event["duration_ms"] >= 0 and datetime.fromisoformat(event["ts"]).tzinfo
    assert all(
        value not in str(events) for value in (PII, VARS["cv_text"], first.system)
    )


def test_f2_2_exhaustion(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeLLM({"extract_cv": PII})
    with pytest.raises(LLMError, match="invalid_json") as caught:
        _run(fake)
    assert PII not in str(caught.value)
    assert len(fake.calls) == 3
    assert "JSON" in fake.calls[-1].user[len(fake.calls[0].user) :]
    assert PII not in fake.calls[-1].user
    assert [event["error"] for event in _events(capsys)] == ["invalid_json"] * 3


def test_f2_2_settings_and_retry_override(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeLLM({"extract_cv": '{"score": "not an integer"}'})
    settings = _settings(llm_max_retries=1)
    for limit, attempts in [(None, 2), (0, 1)]:
        with pytest.raises(LLMError, match="invalid_schema"):
            complete_json(
                "extract_cv",
                VARS,
                Answer,
                settings=settings,
                source="upload",
                transport=fake,
                max_retries=limit,
            )
        assert len(_events(capsys)) == attempts
    assert len(fake.calls) == 3


@pytest.mark.parametrize(
    "source,code",
    [("upload", "api_upload_forbidden"), ("synthetic", "paid_transport_unavailable")],
)
def test_nfr2_api_fails_closed(
    source: Source, code: str, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeLLM({"extract_cv": '{"score": 1}'})
    with pytest.raises(LLMError, match=code):
        complete_json(
            "missing",
            {},
            Answer,
            settings=_settings(llm_mode="api"),
            source=source,
            transport=fake,
        )
    assert fake.calls == [] and _events(capsys) == []


def test_f10_2_missing_variable(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeLLM({"extract_cv": '{"score": 1}'})
    with pytest.raises(PromptError, match="cv_text"):
        complete_json(
            "extract_cv",
            {"cv_id": PII},
            Answer,
            settings=_settings(),
            source="upload",
            transport=fake,
        )
    assert fake.calls == [] and _events(capsys) == []


_PIN_KEY = re.compile(r"[a-z][a-z0-9_]*@[1-9][0-9]*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_PROMPT_FILE = re.compile(r"([a-z][a-z0-9_]*)_v([1-9][0-9]*)\.md")
# Các phiên bản đã phát hành: xóa cả tệp lẫn dòng ghim vẫn bị phát hiện.
_SHIPPED_PINS = frozenset(
    f"{prompt_id}@1"
    for prompt_id in (
        "claim_judge",
        "error_cause",
        "extract_cv",
        "jd_analysis",
        "label_judge",
        "qa",
        "rerank",
        "skill_annotate",
        "summary",
        "synth_cv",
    )
)


def _load_pins(text: str) -> dict[str, str]:
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    assert isinstance(node, yaml.MappingNode) and node.value, "Manifest phải là mapping"
    # safe_load âm thầm ghi đè khóa lặp nên phải kiểm trên cây YAML.
    keys = [str(key.value) for key, _ in node.value]
    assert len(keys) == len(set(keys)), "Manifest có khóa lặp"
    pins: dict[str, str] = yaml.safe_load(text)
    for key, digest in pins.items():
        assert isinstance(key, str) and _PIN_KEY.fullmatch(key), f"Khóa sai: {key}"
        assert isinstance(digest, str) and _DIGEST.fullmatch(digest), (
            f"SHA-256 sai định dạng: {key}"
        )
    return pins


def _check_pins(root: Path, pins: dict[str, str]) -> None:
    actual = {
        f"{match[1]}@{match[2]}": sha256(path.read_bytes()).hexdigest()
        for path in root.glob("*.md")
        if (match := _PROMPT_FILE.fullmatch(path.name))
    }
    assert not (missing := sorted(set(pins) - set(actual))), f"Mất tệp: {missing}"
    assert not (unpinned := sorted(set(actual) - set(pins))), f"Chưa ghim: {unpinned}"
    changed = sorted(key for key in pins if pins[key] != actual[key])
    assert not changed, f"Tệp đã ghim bị sửa: {changed}"
    versions: dict[str, set[int]] = {}
    for key in pins:
        prompt_id, version = key.split("@")
        versions.setdefault(prompt_id, set()).add(int(version))
    for prompt_id, found in versions.items():
        assert found == set(range(1, max(found) + 1)), f"Khuyết version: {prompt_id}"


def test_prompts_immutable() -> None:
    pins = _load_pins((PROMPTS / "IMMUTABLE.yaml").read_text(encoding="utf-8"))
    assert _SHIPPED_PINS <= set(pins)
    active = yaml.safe_load((PROMPTS / "ACTIVE.yaml").read_text(encoding="utf-8"))
    assert {f"{prompt_id}@{version}" for prompt_id, version in active.items()} <= set(
        pins
    )
    _check_pins(PROMPTS, pins)
    verify_prompt_hashes(pins)


@pytest.mark.parametrize(
    "manifest",
    [
        "",
        "{}",
        "- qa@1\n",
        "qa@1: [\n",
        f'qa: "{"0" * 64}"\n',
        f'qa@0: "{"0" * 64}"\n',
        f'qa@01: "{"0" * 64}"\n',
        'qa@1: "abc"\n',
        f'qa@1: "{"A" * 64}"\n',
        f"qa@1: {'1' * 64}\n",
        'qa@1: "FILL_WITH_SHA256SUM"\n',
        f'qa@1: "{"0" * 64}"\nqa@1: "{"1" * 64}"\n',
    ],
)
def test_f10_2_malformed_manifest(manifest: str) -> None:
    with pytest.raises((AssertionError, yaml.YAMLError)):
        _load_pins(manifest)


def test_f10_2_pin_check_detects_drift(tmp_path: Path) -> None:
    v1, v2 = tmp_path / "qa_v1.md", tmp_path / "qa_v2.md"
    v1.write_bytes(b"one\n")
    pins = _load_pins(f'qa@1: "{sha256(v1.read_bytes()).hexdigest()}"\n')
    _check_pins(tmp_path, pins)
    v1.write_bytes(b"one\r\n")
    with pytest.raises(AssertionError, match="bị sửa"):
        _check_pins(tmp_path, pins)
    v1.unlink()
    with pytest.raises(AssertionError, match="Mất tệp"):
        _check_pins(tmp_path, pins)
    v1.write_bytes(b"one\n")
    v2.write_bytes(b"two\n")
    with pytest.raises(AssertionError, match="Chưa ghim"):
        _check_pins(tmp_path, pins)
    v1.unlink()
    with pytest.raises(AssertionError, match="Khuyết version"):
        _check_pins(tmp_path, {"qa@2": sha256(v2.read_bytes()).hexdigest()})


def test_f10_2_runtime_tamper_and_version_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v1 = PROMPTS / "extract_cv_v1.md"
    original = v1.read_bytes()
    files = {v1: original, PROMPTS / "ACTIVE.yaml": b"extract_cv: 1\n"}
    read_bytes = Path.read_bytes

    def read(path: Path) -> bytes:
        return files[path] if path in files else read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    fake = FakeLLM({"extract_cv": '{"score": 1}'})
    result = _run(fake)
    pinned = {result.prompt_version: result.prompt_hash}
    verify_prompt_hashes(pinned)
    files[PROMPTS / "ACTIVE.yaml"] = b"extract_cv: 2\n"
    files[PROMPTS / "extract_cv_v2.md"] = original.replace(
        b"version: 1", b"version: 2", 1
    )
    newer = _run(fake, expected_prompt_hashes=pinned)
    assert (
        newer.prompt_version == "extract_cv@2"
        and newer.prompt_hash != result.prompt_hash
    )
    verify_prompt_hashes(pinned)
    files[v1] += b"\n"
    with pytest.raises(PromptError, match="extract_cv@1"):
        verify_prompt_hashes(pinned)
    files[PROMPTS / "ACTIVE.yaml"] = b"extract_cv: 1\n"
    with pytest.raises(PromptError, match="extract_cv@1"):
        _run(fake, expected_prompt_hashes=pinned)
    assert len(fake.calls) == 2


def test_f10_2_sections_and_file_references(monkeypatch: pytest.MonkeyPatch) -> None:
    jd = load_prompt("jd_analysis").render({"jd_text": "Python"})
    assert "[HYDE_SYSTEM]" not in jd.user and "{requirements_text}" not in jd.user
    qa = load_prompt("qa").render(
        {
            "question": "Python?",
            "context": "[NAME] biết Python",
            "language": "tiếng Việt",
        }
    )
    assert "truy vấn tìm kiếm" not in qa.system
    rerank = load_prompt("rerank")
    variables: dict[str, str | PromptFile] = {
        "rubric": PromptFile("rubric.md"),
        "requirements_json": "[]",
        "top_chunks_of_cv": "",
        "fewshot": "",
    }
    rendered = rerank.render(variables)
    assert "Rubric chấm từng yêu cầu" in rendered.system
    resolve = Path.resolve

    def resolve_link(path: Path, *args: Any, **kwargs: Any) -> Path:
        return (
            PROMPTS.parent / "AGENTS.md"
            if path.name == "outside-link.md"
            else resolve(path, *args, **kwargs)
        )

    monkeypatch.setattr(Path, "resolve", resolve_link)
    for ref in ("../AGENTS.md", str(PROMPTS / "rubric.md"), "outside-link.md"):
        with pytest.raises(PromptError, match="prompts"):
            rerank.render(variables | {"rubric": PromptFile(ref)})
    claim = load_prompt("claim_judge")
    with pytest.raises(PromptError, match="rubric"):
        claim.render(
            {"requirements_json": "[]", "cv_text": "[NAME]", "explanations_json": "[]"}
        )


def test_f10_3_ollama_request_and_usage(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(
        ollama_url="http://ollama.invalid:11434",
        llm_model="qwen3:4b",
        llm_num_ctx=6000,
        llm_timeout_seconds=120,
    )

    def handle(request: httpx.Request) -> httpx.Response:
        assert (
            request.method == "POST"
            and str(request.url) == "http://ollama.invalid:11434/api/chat"
        )
        body = json.loads(request.content)
        assert set(body) == {
            "model",
            "messages",
            "format",
            "stream",
            "options",
            "think",
        }
        assert body["think"] is False
        assert body["format"] == "json"  # Schema không kèm bản rút gọn.
        assert body["model"] == settings.llm_model and body["stream"] is False
        assert body["options"] == {
            "temperature": 0,
            "num_ctx": 6000,
            "num_predict": 3000,
        }
        assert request.extensions["timeout"]["read"] == 120
        assert [msg["role"] for msg in body["messages"]] == ["system", "user"]
        assert VARS["cv_text"] in body["messages"][1]["content"]
        assert all(0 < value <= 120 for value in request.extensions["timeout"].values())
        return httpx.Response(
            200,
            json={
                "model": "fixture-served",
                "message": {"content": '{"score": 9}'},
                "prompt_eval_count": 19,
                "eval_count": 7,
            },
        )

    def mock_ollama(url: str, **options: Any) -> OllamaTransport:
        return OllamaTransport(
            url, http_transport=httpx.MockTransport(handle), **options
        )

    monkeypatch.setattr("core.llm.client.OllamaTransport", mock_ollama)
    result = complete_json(
        "extract_cv",
        VARS,
        Answer,
        settings=settings,
        source="upload",
    )
    assert result.data.score == 9 and result.model == "fixture-served"
    assert (result.usage.tokens_in, result.usage.tokens_out) == (19, 7)
    assert len(_events(capsys)) == 1


def test_ac10_3_2_log_excludes_text_and_untrusted_metadata(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeLLM({"extract_cv": '{"score": 1}'}, model=PII)
    assert _run(fake, run_id=PII, cv_id=PII).model == PII
    (event,) = _events(capsys)
    assert event["model"] == "fixture-requested" and event["level"] == "info"
    assert not {"cv_id", "run_id", "tokens_in", "tokens_out"}.intersection(event)
    assert PII not in str(event) and VARS["cv_text"] not in event.values()


@pytest.mark.parametrize("failure", ["http", "timeout", "envelope"])
def test_f10_3_transport_failure_is_sanitized(
    failure: str, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _settings(ollama_url="http://ollama.invalid:11434")

    def handle(request: httpx.Request) -> httpx.Response:
        if failure == "timeout":
            raise httpx.ReadTimeout(PII, request=request)
        return httpx.Response(503 if failure == "http" else 200, text=PII)

    transport = OllamaTransport(
        settings.ollama_url, http_transport=httpx.MockTransport(handle)
    )
    with pytest.raises(LLMError, match="transport_error") as caught:
        complete_json(
            "extract_cv",
            VARS,
            Answer,
            settings=settings,
            source="upload",
            transport=transport,
        )
    assert caught.value.__context__ is None
    events = _events(capsys)
    assert len(events) == 1 and events[0]["error"] == "transport_error"
    assert PII not in str(events) and PII not in str(caught.value)


def test_fakes_deterministic_and_keyed() -> None:
    embedding = FakeEmbedding()
    values = embedding.encode(["Python", "Docker", "Python"])
    assert values == FakeEmbedding().encode(["Python", "Docker", "Python"])
    assert values[0] == values[2] != values[1]
    pairs = [("Python", "Docker"), ("Python", "Python Docker")]
    scores = FakeCrossEncoder().predict(pairs)
    assert scores == FakeCrossEncoder().predict(pairs) and scores[0] < scores[1]
    fake = FakeLLM({"extract_cv": '{"score": 1}', "jd_analysis": '{"score": 2}'})
    assert _run(fake).data.score == 1
    assert (
        complete_json(
            "jd_analysis",
            {"jd_text": "Python"},
            Answer,
            settings=_settings(),
            source=None,
            transport=fake,
        ).data.score
        == 2
    )
