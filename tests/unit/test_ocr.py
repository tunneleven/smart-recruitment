"""EXT-OCR — Đọc ảnh, che PII trong chữ OCR và đo ảnh hưởng của OCR."""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pymupdf
import pytest

from core.ingestion.anonymize import anonymize
from core.ingestion.normalize import normalize_text
from core.ingestion.ocr import OCRError, OCRResult, TesseractOCR, build_ocr, parse_tsv
from core.ingestion.ocr_check import check_ocr
from core.ingestion.parse import ParseError, assemble, parse_cv
from core.schemas import RunConfig
from eval import ocr_robustness
from eval.ocr_robustness import error_rates, scan_pdf, skill_scores
from tests.integration.test_eval_mc_md import write_config, write_dataset

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SCAN = FIXTURES / "cv_scan_no_text.pdf"
SKILLS = FIXTURES / "skills_seed.yaml"
HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num"
    "\tleft\ttop\twidth\theight\tconf\ttext"
)
_ROWS = [
    "1\t1\t0\t0\t0\t0\t0\t0\t9\t9\t-1\t",
    '5\t1\t1\t1\t1\t1\t0\t0\t9\t9\t90\t"Kỹ',
    "5\t1\t1\t1\t1\t2\t0\t0\t9\t9\t80\tnăng",
    "5\t1\t1\t1\t2\t1\t0\t0\t9\t9\t70\t2020",
    "5\t1\t1\t1\t2\t2\t0\t0\t9\t9\t60\t~",
    "5\t1\t1\t1\t2\t3\t0\t0\t9\t9\t50\tnay",
    "5\t1\t2\t1\t1\t1\t0\t0\t9\t9\t95\t ",
    "5\t1\t3\t1\t1\t1\t0\t0\t9\t9\t40\tPython",
]
TSV = "\n".join([HEADER, *_ROWS])
Run = Callable[..., subprocess.CompletedProcess[bytes]]


def _fake_run(
    calls: list[tuple[list[str], bytes]], *, langs: str = "eng\nvie\n", code: int = 0
) -> Run:
    def run(
        command: list[str], **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        image = options["input"]
        assert isinstance(image, bytes)
        calls.append((command, image))
        out = {"--list-langs": langs, "--version": "tesseract 5.3.4\n"}.get(
            command[1], TSV
        )
        status = code if command[1] == "stdin" else 0
        return subprocess.CompletedProcess(command, status, out.encode(), b"/secret")

    return run


def test_ext_ocr_tsv_keeps_blocks_lines_and_confidence() -> None:
    blocks, scores = parse_tsv(TSV)
    assert blocks == ['"Kỹ năng\n2020 - nay', "Python"]
    assert scores == [90, 80, 70, 60, 50, 40]


def test_ext_ocr_reads_pages_through_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], bytes]] = []
    monkeypatch.setattr(subprocess, "run", _fake_run(calls))
    result = TesseractOCR().read(SCAN)
    assert result.engine == "tesseract@5.3.4 (vie+eng)"
    assert result.mean_confidence == 65
    assert result.parsed.page_count == 1
    for span in result.parsed.spans:
        assert result.parsed.raw_text[span.start : span.end] == span.text
        assert span.page == 1
    command, image = calls[-1]
    assert command == ["tesseract", "stdin", "stdout", "-l", "vie+eng", "tsv"]
    assert image.startswith(b"\x89PNG")


@pytest.mark.parametrize(
    ("langs", "code", "expected"),
    [("eng\n", 0, "ocr_unavailable"), ("eng\nvie\n", 1, "ocr_failed")],
)
def test_ext_ocr_errors_carry_only_a_code(
    monkeypatch: pytest.MonkeyPatch, langs: str, code: int, expected: str
) -> None:
    monkeypatch.setattr(subprocess, "run", _fake_run([], langs=langs, code=code))
    with pytest.raises(OCRError) as caught:
        TesseractOCR().read(SCAN)
    assert str(caught.value) == caught.value.code == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FileNotFoundError("/secret"), "ocr_unavailable"),
        (subprocess.TimeoutExpired("tesseract", 1), "ocr_failed"),
    ],
)
def test_ext_ocr_missing_program_and_timeout(
    monkeypatch: pytest.MonkeyPatch, error: Exception, expected: str
) -> None:
    def run(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(OCRError) as caught:
        TesseractOCR().read(SCAN)
    assert caught.value.code == expected


def test_ext_ocr_limits_pages_and_image_size(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], bytes]] = []
    monkeypatch.setattr(subprocess, "run", _fake_run(calls))
    path = tmp_path / "large.pdf"
    with pymupdf.open() as document:
        document.new_page(width=10_000, height=10_000)
        document.new_page()
        document.save(path)
    with pytest.raises(OCRError) as caught:
        TesseractOCR(max_pages=1).read(path)
    assert caught.value.code == "ocr_too_many_pages"
    assert all(command[1] != "stdin" for command, _ in calls)

    TesseractOCR(max_pages=2).read(path)
    pixmap = pymupdf.Pixmap(calls[-2][1])
    assert pixmap.width * pixmap.height <= 40_000_000

    (tmp_path / "broken.pdf").write_bytes(b"%PDF-broken")
    with pytest.raises(ParseError):
        TesseractOCR().read(tmp_path / "broken.pdf")


@pytest.mark.parametrize(
    ("text", "secrets"),
    [
        ("Email: demo10(example.com | Điện thoại: O9O0 000 010", ("demo10", "010")),
        ("Email an.nguyen gmail.com l Dien thoai: 0987,654,321", ("nguyen", "654")),
        ("Email: binh tran@x.com", ("binh", "tran")),
        ("tranbinhQgmail.com", ("tranbinh",)),
        ("a.binh©x.vn 0987 654 32l", ("binh", "0987", "32l")),
        ("Dia chỉ: 45 Nguyen Trai | Gioi tinh: Nữ", ("Nguyen Trai", "Nữ")),
        ("Ngay sinh: 2O/11/1995\nCCCD: O79 095 001 234", ("1995", "095")),
    ],
)
def test_ext_ocr_masks_misread_pii(text: str, secrets: tuple[str, ...]) -> None:
    result = anonymize(text, "vi", "cv_00000001", ner=lambda *_: [], ocr=True)
    assert not [value for value in secrets if value in result.anon_text]
    for entity in result.entities:
        assert text[entity.start : entity.end] == entity.original_value


def test_ext_ocr_masking_keeps_work_content() -> None:
    text = (
        "Công ty ABC (abc.com)\n03/2018 - 04/2020\nEmail marketing: chạy chiến dịch\n"
        "Phone: iOS, Android\nNode.js, ASP.NET, 2019 - 2022"
    )
    result = anonymize(text, "vi", "cv_00000001", ner=lambda *_: [], ocr=True)
    assert result.anon_text == text


def test_ext_ocr_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.config import Settings

    monkeypatch.delenv("OCR_ENGINE", raising=False)
    settings = Settings(_env_file=None, pii_key="test")  # type: ignore[call-arg]
    assert build_ocr(settings) is None
    enabled = settings.model_copy(update={"ocr_engine": "tesseract"})
    assert isinstance(build_ocr(enabled), TesseractOCR)


def test_ac_ocr_2_error_rates_and_skill_scores() -> None:
    assert error_rates([("a b\nc d", "a b c d")]) == (0, 0)
    cer, wer = error_rates([("abcd efgh", "abcx efgh"), ("a", "a")])
    assert (cer, wer) == (pytest.approx(1 / 10), pytest.approx(1 / 3))
    assert skill_scores([({"a", "b"}, {"a"}), ({"c"}, {"c", "d"})]) == (
        pytest.approx(2 / 3),
        pytest.approx(2 / 3),
        pytest.approx(2 / 3),
    )
    with pytest.raises(ValueError):
        error_rates([("", "x")])


def test_ac_ocr_2_scan_has_pages_but_no_text_layer(tmp_path: Path) -> None:
    content, pages = scan_pdf("Kỹ năng <Python> & SQL\n" * 120, dpi=72)
    parsed = parse_cv("scan.pdf", content=content)
    assert pages == parsed.page_count
    assert pages is not None and pages > 1
    assert parsed.raw_text.strip() == ""


class _ReadsOriginal:
    """Trả lại văn bản gốc theo tên tệp, có thể xóa hết một CV."""

    def __init__(self, data: Path, blank: str | None = None) -> None:
        rows = (data / "anonymized/d1/cvs.jsonl").read_text("utf-8").splitlines()
        self.texts = {
            row["cv_id"]: "?" if row["cv_id"] == blank else row["anon_text"]
            for row in map(json.loads, rows)
        }

    def read(self, path: str | Path) -> OCRResult:
        return OCRResult(
            parsed=assemble([[self.texts[Path(path).stem]]], 1),
            engine="fake@1",
            mean_confidence=90,
        )


def test_ac_ocr_2_script_prints_three_metrics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = write_dataset(tmp_path)
    config = write_config(tmp_path, "tfidf")
    out = tmp_path / "report.json"
    args = ["--config", str(config), "--data-root", str(data), "--workers", "1"]
    args += ["--skills", str(SKILLS), "--scan-dpi", "72", "--out", str(out)]

    assert ocr_robustness.main(args, engine=_ReadsOriginal(data)) == 0
    printed = capsys.readouterr().out
    assert "CER 0.00%, WER 0.00%" in printed
    assert "F1" in printed and "|Δrank| trung bình 0.000" in printed
    same = json.loads(out.read_text("utf-8"))
    assert same["ndcg_original"] == same["ndcg_ocr"]

    ids = sorted(_ReadsOriginal(data).texts)
    changed = [
        json.loads(out.read_text("utf-8"))["cer"]
        for cv_id in ids
        if ocr_robustness.main(args, engine=_ReadsOriginal(data, cv_id)) == 0
    ]
    assert len(changed) == len(ids) and min(changed) > 0


def test_ac_ocr_2_refuses_test_split(tmp_path: Path) -> None:
    config = RunConfig.model_validate(
        {
            "name": "x",
            "dataset": "resume_jd_fit_en",
            "split": "test",
            "method": "tfidf",
            "seed": 13,
        }
    )
    with pytest.raises(ValueError, match="test"):
        ocr_robustness.measure_ocr_robustness(
            config,
            data_root=tmp_path,
            engine=_ReadsOriginal(write_dataset(tmp_path)),
            taxonomy=None,  # type: ignore[arg-type]
        )


@pytest.mark.slow
@pytest.mark.parametrize("dpi", [100, 150, 200])
def test_ext_ocr_real_tesseract_leaks_no_contact(tmp_path: Path, dpi: int) -> None:
    """Mọi CV giả lập, chụp thành ảnh rồi đọc thật: không lộ email, SĐT, ngày sinh."""
    command = os.environ.get("TESSERACT_CMD", "tesseract")
    if shutil.which(command) is None:
        pytest.skip("cần tesseract với gói vie và eng")
    expected = json.loads((FIXTURES / "expected/pii_values.json").read_text("utf-8"))
    checked = 0
    for source in sorted(FIXTURES.glob("cv_synth_*.txt")):
        path = tmp_path / f"{source.stem}.pdf"
        path.write_bytes(scan_pdf(source.read_text("utf-8"), dpi=dpi)[0])
        result = TesseractOCR(command=command).read(path)
        parsed = result.parsed
        assert not check_ocr(parsed.raw_text, parsed.page_count or 0).needs_ocr
        clean = normalize_text(parsed.raw_text)
        anon = anonymize(clean.clean_text, clean.lang, "cv_00000001", ocr=True)
        squeezed = re.sub(r"[\s.,-]", "", anon.anon_text)
        for kind, values in expected[f"cv_0a1b2c{source.stem[9:11]}"].items():
            if kind in {"email", "phone", "dob", "address", "name"}:
                for value in values:
                    checked += 1
                    assert re.sub(r"[\s.,-]", "", value) not in squeezed, kind
                    if kind == "email":
                        assert value.split("@")[0] not in anon.anon_text
    assert checked
