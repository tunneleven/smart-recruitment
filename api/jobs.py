"""T05 — Job nội bộ với trạng thái có khóa và dữ liệu lỗi đã lọc."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

Progress = Callable[[float], None]
JobWork = Callable[[Progress], str | None]


class JobState(BaseModel):
    """T05 — Ảnh chụp trạng thái job cho API, không chứa văn bản xử lý."""

    job_id: str
    type: str
    status: Literal["queued", "running", "done", "failed"] = "queued"
    progress: Annotated[float, Field(ge=0, le=1)] = 0
    result_ref: str | None = None
    error: str | None = None


class Jobs:
    """T05 — Điều phối job I/O; mỗi tác vụ tự mở phiên DB của mình."""

    def __init__(self, workers: int = 1) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="recruitment"
        )
        self._lock = Lock()
        self._states: dict[str, JobState] = {}

    def submit(self, job_type: str, run: JobWork) -> JobState:
        """T05 — Trả trạng thái queued kể cả khi worker đã bắt đầu xử lý."""
        state = JobState(job_id=f"job_{uuid4().hex}", type=job_type)
        with self._lock:
            self._states[state.job_id] = state.model_copy()
            try:
                self._executor.submit(self._run, state.job_id, run)
            except RuntimeError:
                del self._states[state.job_id]
                raise
        return state

    def _run(self, job_id: str, run: JobWork) -> None:
        with self._lock:
            self._states[job_id].status = "running"

        def update(value: float) -> None:
            if not 0 <= value <= 1:
                raise ValueError("Tiến độ nằm ngoài [0, 1]")
            with self._lock:
                state = self._states[job_id]
                if state.status == "running":
                    state.progress = max(state.progress, value)

        try:
            ref = run(update)
        except Exception:  # noqa: BLE001 — không đưa nội dung lỗi nghiệp vụ sang API
            with self._lock:
                self._states[job_id].status = "failed"
                self._states[job_id].error = "job_failed"
        else:
            with self._lock:
                state = self._states[job_id]
                state.status = "done"
                state.result_ref = ref
                state.progress = 1

    def get(self, job_id: str) -> JobState | None:
        """T05 — Đọc bản sao nhất quán dưới khóa."""
        with self._lock:
            state = self._states.get(job_id)
            return state.model_copy() if state is not None else None

    def close(self) -> None:
        """T05 — Chờ job đang chạy xong trước khi đóng DB."""
        self._executor.shutdown(wait=True)
