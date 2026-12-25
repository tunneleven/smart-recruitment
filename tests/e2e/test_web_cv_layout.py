"""F6.5 — CV được chia khối để dễ đọc mà không đổi ký tự nào."""

from typing import Any

import pytest

pytestmark = pytest.mark.slow

TEXT = (
    "Professional SummaryBuilds reports for shops.Writes SQL in Spark 🐍 daily\n"
    "Work History10/2020toCurrentData AnalystDemo Shop–Riverton,WY,"
    "Built dashboards.Used PowerPoint and JavaScript\n"
    "Kỹ năng\n- Python <b>\n"
)
RUN = """async ([text, quote]) => {
  const { highlight, locate } = await import('./text.js');
  const at = locate(text, quote), row = { req_id: 'r1', requirement: 'x',
    evidence: [{ quote: at.quote, verified: true }] };
  const box = document.createElement('div');
  box.innerHTML = highlight(text, [{ ...at, req_id: 'r1' }], [row], 'r1');
  return { text: box.textContent, tags: box.querySelectorAll('b').length,
    marked: [...box.querySelectorAll('mark.cur')].map(e => e.textContent).join(''),
    blocks: [...box.children].map(e => [e.className, e.textContent.trim()]) };
}"""


def test_f6_5_cv_layout_keeps_text_and_marks(sample_site: Any) -> None:
    """Tiêu đề, công việc, từng ý tách riêng; trích dẫn vẫn đúng chỗ."""
    page = sample_site
    page.goto(f"{page.base}/home/")
    quote = "shops.Writes SQL in Spark 🐍 daily"
    found = page.evaluate(RUN, [TEXT, quote])
    assert found["text"] == TEXT
    assert found["marked"] == quote
    assert found["tags"] == 0
    for block in (
        ["c-h", "Professional Summary"],
        ["c-li", "Builds reports for shops."],
        ["c-d", "10/2020toCurrent"],
        ["c-j", "Data AnalystDemo Shop–Riverton,WY,"],
        ["c-li", "Used PowerPoint and JavaScript"],
        ["c-h", "Kỹ năng"],
        ["c-b", "- Python <b>"],
    ):
        assert block in found["blocks"]
