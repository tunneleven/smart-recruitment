"""T64 — Trang Quản trị: từ điển, cấu hình và prompt."""

from collections.abc import Callable

from streamlit.testing.v1 import AppTest
from ui_helpers import PII, FakeAPI, assert_clean, button, page_text, values

PAGE = "pages/5_Quan_tri.py"
Open = Callable[[str], AppTest]


def test_t64_loads_config_and_prompts_with_masked_keys(
    mock_mode: None, open_page: Open
) -> None:
    page = open_page(PAGE)
    assert_clean(page)
    text = page_text(page)
    assert "llm_api_key,****" in text
    assert "rerank@1" in text
    assert "Chế độ mẫu" in values(page.warning)
    assert PII.search(text) is None


def test_t64_raw_key_from_api_is_masked(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.returns("GET", "/config", {"llm_api_key": "sk-khong-duoc-hien"})
    page = open_page(PAGE)
    assert_clean(page)
    assert "sk-khong-duoc-hien" not in page_text(page)


def test_f3_1_alias_conflict_is_vietnamese(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    page.selectbox(key="skill_choice").select("django").run()
    page.text_area(key="aliases_django_0").input("postgres")
    button(page, "Lưu kỹ năng").click().run()
    assert_clean(page)
    assert "Tên hoặc bí danh đã được dùng cho kỹ năng khác." in values(page.error)


def test_f3_2_add_alias_and_delete(fake_api: FakeAPI, open_page: Open) -> None:
    page = open_page(PAGE)
    page.selectbox(key="skill_choice").select("docker").run()
    page.text_area(key="aliases_docker_0").input("docker engine\n")
    button(page, "Lưu kỹ năng").click().run()
    assert_clean(page)
    body = next(k["json"] for m, p, k in fake_api.calls if m == "PUT")
    assert body["aliases"] == ["docker engine"] and body["skill_id"] == "docker"
    assert "Đã lưu kỹ năng docker" in values(page.success)
    page.checkbox(key="skill_confirm_docker").check().run()
    button(page, "Xóa kỹ năng").click().run()
    assert_clean(page)
    assert "Đã xóa kỹ năng docker" in values(page.success)


def test_f3_1_add_needs_id_and_name(mock_mode: None, open_page: Open) -> None:
    page = open_page(PAGE)
    button(page, "Lưu kỹ năng").click().run()
    assert "Cần nhập mã kỹ năng và tên" in values(page.error)


def test_ac_ui_3_admin_errors(fake_api: FakeAPI, open_page: Open) -> None:
    fake_api.fail("GET", "/skills", 503, "taxonomy_unavailable")
    fake_api.fail("GET", "/config", 500, "internal_error")
    fake_api.fail("GET", "/prompts", 503, "prompts_unavailable")
    page = open_page(PAGE)
    assert_clean(page)
    text = values(page.error)
    assert "từ điển kỹ năng" in text
    assert "lỗi nội bộ" in text
    assert "danh sách prompt" in text


def test_f3_4_suggestions_missing_endpoint_is_not_an_error(
    fake_api: FakeAPI, open_page: Open
) -> None:
    fake_api.fail("GET", "/skills/suggestions", 405, "method_not_allowed")
    page = open_page(PAGE)
    assert_clean(page)
    assert "Chưa xem được gợi ý" in values(page.caption)
