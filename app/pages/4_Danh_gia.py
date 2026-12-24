"""T63 — Trang Đánh giá: chạy thí nghiệm và đọc báo cáo (UC13, UC14)."""  # noqa: N999

from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from app import client, reports
from app.client import APIClientError, is_mock
from app.components.common import guard, md, method_label, page_header, show_error
from app.components.jobs import follow_job, pending_job, start_job

# Chép nguyên văn từ docs/EVALUATION.md §7.
CIRCULARITY_WARNING = (
    "Nhãn của tập tiếng Việt D4, nhãn kỹ năng chuẩn, nhãn PII của CV giả lập và "
    "phần chấm giải thích đều do LLM sinh ra (theo quyết định của nhóm ngày "
    "23/12/2026, không có bước gán tay hay chấm tay). Vì hệ thống được đánh giá "
    "cũng dùng LLM, kết quả trên các nhãn này có nguy cơ vòng lặp (circularity): "
    "giám khảo và hệ thống có thể cùng thiên lệch. Bộ dữ liệu công khai tiếng Anh "
    "với nhãn có sẵn (D1, D2) là thước đo chính; số liệu trên D4 chỉ là bổ trợ."
)
DATASETS = {
    "resume_jd_fit_en": "D1 (tiếng Anh, công khai)",
    "resume_fit_data_en": "D2 (tiếng Anh, công khai)",
    "team_vi": "D4 (tiếng Việt, nhãn do LLM chấm)",
}
JOB_KEY = "eval_job"
BIAS_KEY = "bias_job"
_COST = ("Giây/CV", "Token/CV", "Chi phí/CV")


def _run_section() -> None:
    st.subheader("Chạy thí nghiệm")
    configs = reports.load_configs()
    if not configs:
        st.info("Không tìm thấy file cấu hình trong thư mục eval/configs.")
        return
    name = st.selectbox("File cấu hình", list(configs), key="eval_config")
    config = configs[name]
    st.caption(
        md(
            f"{DATASETS.get(config['dataset'], config['dataset'])} · "
            f"{method_label(config['method'])} · seed {config.get('seed', '—')}"
        )
    )
    split = st.radio("Tập dữ liệu", ["val", "test"], horizontal=True, key="eval_split")
    final = False
    if split == "test":
        st.warning(
            "Tập test chỉ chạy một lần với cấu hình đã chốt. Không dùng kết quả để "
            "chỉnh tham số."
        )
        final = st.checkbox("Chạy cuối cùng", key="eval_final")
    busy = pending_job(JOB_KEY) is not None or pending_job(BIAS_KEY) is not None
    blocked = busy or (split == "test" and not final)
    body = {**config, "split": split, "final": final}
    chosen = None
    with st.container(horizontal=True, gap="small"):
        if st.button("Chạy đánh giá", disabled=blocked, type="primary"):
            chosen = (JOB_KEY, client.start_eval)
        if st.button("Chạy kiểm tra thiên lệch", disabled=blocked):
            chosen = (BIAS_KEY, client.start_bias)
    if chosen:
        key, start = chosen
        try:
            start_job(key, start(body))
        except APIClientError as error:
            show_error(error)
        else:
            st.rerun()


def _run_done(job: dict[str, Any], context: dict[str, Any]) -> None:
    # TODO(spec): hiểu `result_ref` của job đánh giá là run_id.
    st.session_state["eval_run_id"] = job.get("result_ref")


def _bias_done(job: dict[str, Any], context: dict[str, Any]) -> None:
    st.session_state["bias_notice"] = (
        "Đã chạy xong kiểm tra thiên lệch. Kết quả nằm trong thư mục báo cáo."
    )


def _latest_run() -> None:
    notice = st.session_state.get("bias_notice")
    if notice:
        st.success(notice)
    run_id = st.session_state.get("eval_run_id")
    if not run_id:
        return
    st.subheader("Lượt vừa chạy")
    st.text(f"Mã run: {run_id}")
    if is_mock():
        st.caption("SỐ LIỆU MẪU, không phải kết quả thực nghiệm.")
    try:
        metrics = client.get_eval_metrics(run_id)
    except APIClientError as error:
        show_error(error)
    else:
        # TODO(spec): API.md không mô tả phản hồi metrics; hiện các giá trị đơn.
        flat = metrics.get("metrics", metrics)
        rows = [
            {"Chỉ số": key, "Giá trị": str(value)}
            for key, value in flat.items()
            if isinstance(value, (int, float, str)) and key != "run_id"
        ]
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True)
        else:
            st.info("API chưa trả chỉ số nào cho lượt này.")
    try:
        errors = client.get_eval_errors(run_id)
    except APIClientError as error:
        show_error(error)
    else:
        if errors:
            st.markdown("**Các cặp sai lớn nhất**")
            st.dataframe(pd.DataFrame(errors), hide_index=True, width="stretch")


def _chart(rows: list[dict[str, str]]) -> None:
    points = []
    for row in rows:
        parsed = reports.parse_cell(row.get("nDCG@10"))
        if parsed:
            value, low, high = parsed
            points.append(
                {
                    "Phương pháp": row.get("Phương pháp", ""),
                    "nDCG@10": value,
                    "CI thấp": low,
                    "CI cao": high,
                }
            )
    if not points:
        st.info("Báo cáo chưa có nDCG@10 để vẽ.")
        return
    frame = pd.DataFrame(points)
    y = alt.Y("Phương pháp:N", title=None, sort=None, axis=alt.Axis(labelLimit=240))
    base = alt.Chart(frame)
    tooltip = ["Phương pháp", "nDCG@10", "CI thấp", "CI cao"]
    bars = base.mark_bar(color="#2a78d6", cornerRadiusEnd=4, size=20).encode(
        x=alt.X(
            "nDCG@10:Q",
            scale=alt.Scale(domain=[0, 1]),
            axis=alt.Axis(tickCount=5, format=".2f"),
        ),
        y=y,
        tooltip=tooltip,
    )
    layers = bars
    intervals = frame.dropna(subset=["CI thấp", "CI cao"])
    if not intervals.empty:
        layers += (
            alt.Chart(intervals)
            .mark_errorbar(ticks=True, color="#8a8a86", thickness=2)
            .encode(x=alt.X("CI thấp:Q", title="nDCG@10"), x2="CI cao:Q", y=y)
        )
    st.altair_chart(layers.properties(height=44 * len(frame) + 80), width="stretch")
    if len(intervals) < len(frame):
        st.caption("Phương pháp không có vạch khoảng tin cậy: báo cáo chưa ghi CI95.")


def _table(rows: list[dict[str, str]], columns: list[str] | None = None) -> None:
    frame = pd.DataFrame(rows)
    if columns:
        frame = frame[[c for c in columns if c in frame.columns]]
    st.dataframe(frame, hide_index=True, width="stretch")


def _report_section() -> None:
    st.subheader("Kết quả đã lưu")
    st.warning(CIRCULARITY_WARNING)
    names = reports.list_reports()
    if not names:
        st.info(
            "Chưa có báo cáo nào (reports/*/comparison.csv). Chạy thí nghiệm rồi "
            "sinh báo cáo bằng `python -m eval.report`."
        )
        return
    name = st.selectbox("Báo cáo", names, key="eval_report")
    rows = reports.read_table(name, "comparison.csv")
    if not rows:
        st.error("Không đọc được comparison.csv của báo cáo này.")
        return
    if name == reports.SAMPLE_REPORT and is_mock():
        st.error("SỐ LIỆU MẪU: các con số dưới đây là bịa để minh họa giao diện.")
    comparison, chart, cost, bias, errors = st.tabs(
        ["Bảng so sánh", "Biểu đồ nDCG@10", "Chi phí", "Thiên lệch", "Lỗi"]
    )
    with comparison:
        st.caption("Ô ghi “giá trị [CI95 thấp, cao]”; “—” là chưa có số liệu.")
        _table(rows)
    with chart:
        datasets = list(dict.fromkeys(row.get("Dataset", "") for row in rows))
        for dataset in datasets:
            label = f"Bộ dữ liệu {dataset}"
            if dataset == "D4":
                label += " — nhãn do LLM chấm"
            st.markdown(f"**{md(label)}**")
            _chart([row for row in rows if row.get("Dataset", "") == dataset])
    with cost:
        _table(rows, ["Dataset", "Phương pháp", *_COST])
    with bias:
        _table(rows, ["Dataset", "Phương pháp", "Δrank"])
        # TODO(spec): chưa có định dạng file báo cáo thiên lệch; đọc bias.csv.
        detail = reports.read_table(name, "bias.csv")
        if detail:
            _table(detail)
        else:
            st.info("Báo cáo này chưa có bảng kiểm tra thiên lệch (bias.csv).")
        st.caption("Phép thử chỉ đổi tên, không phủ hết các dạng thiên lệch.")
    with errors:
        # TODO(spec): chưa có định dạng file phân tích lỗi; đọc errors.csv.
        detail = reports.read_table(name, "errors.csv")
        if detail:
            _table(detail)
        else:
            st.info("Báo cáo này chưa có bảng phân tích lỗi (errors.csv).")


page_header("Đánh giá")
with guard():
    _run_section()
slot = st.container()
with guard():
    _latest_run()
with guard():
    _report_section()
with slot, guard():
    follow_job(JOB_KEY, "Đánh giá", _run_done)
    follow_job(BIAS_KEY, "Kiểm tra thiên lệch", _bias_done)
