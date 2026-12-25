"""F10.1 — Cấu hình ứng dụng từ biến môi trường và tệp dotenv."""

from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    AliasGenerator,
    Field,
    ModelWrapValidatorHandler,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails
from pydantic_settings import BaseSettings, SettingsConfigDict

# F5.7, `docs/EVALUATION.md` §4 — đo độ ổn định: số CV và số lần chạy lại.
EVAL_STABILITY_CVS = 20
EVAL_STABILITY_REPEATS = 3
# F9.4 — số giải thích lấy mẫu cho giám khảo chấm claim correctness.
EVAL_CLAIM_SAMPLE = 50
# F9.6 — bootstrap theo JD cho khoảng tin cậy và kiểm định paired.
EVAL_BOOTSTRAP_RESAMPLES = 10_000
EVAL_CONFIDENCE = 0.95
EVAL_SIGNIFICANCE_LEVEL = 0.05
# F9.8 — số cặp sai lớn nhất được xuất; ngưỡng "nhãn 3 ngoài top", "nhãn 0 trong top".
EVAL_ERROR_TOP = 20
EVAL_ERROR_HIGH_TOP = 10
EVAL_ERROR_LOW_TOP = 5
# F9.5 — số CV của tập được chọn để kiểm tra phản thực tế.
EVAL_BIAS_CVS = 30
# EXT-OCR — số CV val được chụp thành ảnh để đo ảnh hưởng của OCR.
EVAL_OCR_CVS = 30


class Settings(BaseSettings):
    """F10.1 — Tên thuộc tính viết thường, tên biến môi trường viết hoa."""

    model_config = SettingsConfigDict(
        alias_generator=AliasGenerator(validation_alias=str.upper),
        case_sensitive=True,
        populate_by_name=True,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    llm_mode: Literal["local", "api"] = "local"
    llm_model: str = "qwen3:4b"
    ollama_url: str = "http://localhost:11434"
    llm_api_model: str | None = None
    llm_api_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    embed_model: str = "BAAI/bge-m3"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    # F5.6 — llama-server chạy model trên; trống thì dùng torch/transformers nếu có.
    rerank_url: str | None = None
    vector_db: Literal["qdrant", "chroma"] = "qdrant"
    qdrant_url: str = "http://localhost:6333"
    db_url: str = "sqlite:///data/app.db"
    pii_db_url: str = "sqlite:///data/pii/pii.db"
    pii_key: SecretStr = Field(repr=False, exclude=True)

    max_file_mb: int = 5
    max_files_per_upload: int = 200
    # EXT-OCR — "none" chỉ gắn cờ needs_ocr; "tesseract" đọc CV ảnh trên máy.
    ocr_engine: Literal["none", "tesseract"] = "none"
    tesseract_cmd: str = "tesseract"
    ocr_languages: str = Field(default="vie+eng", pattern=r"^\w+(\+\w+)*$")
    ocr_dpi: int = Field(default=300, ge=72, le=600)
    ocr_max_pages: int = Field(default=10, ge=1)
    ocr_page_timeout_seconds: float = Field(default=60, gt=0)
    # Dưới mức này chữ quá sai để ẩn danh và chấm điểm: CV giữ needs_ocr.
    ocr_min_confidence: float = Field(default=60, ge=0, le=100)
    chunk_min_tokens: int = 200
    chunk_max_tokens: int = 400
    chunk_overlap: float = 0.15
    retrieve_top_chunks: int = 100
    rrf_k: int = 60
    top_n: int = 20
    top_n_llm: int = 20
    top_k: int = 10
    qa_top_chunks: int = 10
    # F7.2, F7.3 — số chunk đưa vào cross-encoder, trần mỗi CV và trần ngữ cảnh
    # để Ollama không cắt đầu prompt mà không báo.
    qa_rerank_candidates: int = 50
    qa_max_chunks_per_cv: int = 3
    # F7.2 — trọng số RRF của danh sách CV có kỹ năng được hỏi.
    qa_skill_weight: float = Field(default=1.0, ge=0)
    qa_max_context_tokens: int = 2000
    # F7.10 — trần khi đọc cả một CV; dài hơn thì chỉ gửi các đoạn liên quan nhất.
    qa_person_max_tokens: int = Field(default=4500, ge=400)
    # F7.8 — số CV khớp tối đa được LLM kiểm tra và số CV mỗi lần gọi.
    qa_judge_max_cvs: int = Field(default=40, ge=0)
    qa_judge_batch_size: int = Field(default=8, ge=1, le=20)
    qa_max_question_chars: int = 500
    # F7.6 — số lượt giữ mỗi phiên và số phiên giữ trong bộ nhớ.
    qa_history_turns: int = 5
    qa_max_sessions: int = 100
    citation_fuzz_threshold: int = 90
    must_have_penalty: float = 0.7
    llm_max_retries: int = 2
    # Prompt và câu trả lời dùng chung chỗ này; tràn thì Ollama 0.13.5 treo.
    llm_num_ctx: int = Field(default=8192, ge=2048)
    llm_timeout_seconds: float = Field(default=240, gt=0)
    llm_rerank_permutations: int = Field(default=1, ge=1, le=6)

    # F5.4, F5.5 — trọng số danh sách RRF và số chunk giữ cho mỗi (CV, yêu cầu).
    rrf_bm25_weight: float = 1.0
    rrf_dense_weight: float = 1.0
    best_chunks_per_requirement: int = 3
    # F5.6 — kích thước lô cross-encoder.
    rerank_batch_size: int = 16
    # F5.7 — CV đủ ngắn thì gửi cả CV; nếu không, chặn phần CV để vừa ngữ cảnh model.
    llm_full_cv_max_tokens: int = 1500
    llm_rerank_max_cv_tokens: int = 2000
    # F6.4 — ngôn ngữ và độ dài tối đa của tóm tắt.
    summary_language: str = "tiếng Việt"
    summary_max_chars: int = 600
    # F6.6 — độ dài trích dẫn trong bảng so sánh.
    compare_quote_max_chars: int = 160
    # F10.4 — độ dài tối đa của ghi chú phản hồi.
    feedback_note_max_chars: int = 2000
    # NFR-7 — N lớn nhất của một lượt sàng lọc.
    screening_max_n: int = 50

    judge_model_a: str | None = None
    judge_model_b: str | None = None
    judge_model_c: str | None = None
    judge_api_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    generator_model: str | None = None
    llm_budget_usd: Decimal | None = None
    # F9.3 — bảng giá để ước tính chi phí M-D' (USD mỗi triệu token); local = 0.
    llm_api_price_in_per_mtok: Decimal | None = None
    llm_api_price_out_per_mtok: Decimal | None = None

    @field_validator("pii_key")
    @classmethod
    def _require_nonblank_pii_key(cls, key: SecretStr) -> SecretStr:
        if not key.get_secret_value().strip():
            raise ValueError("PII_KEY không được để trống")
        return key

    @model_validator(mode="wrap")
    @classmethod
    def _redact_validation_inputs(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        try:
            return handler(data)
        except ValidationError as error:
            # Lỗi thiếu trường có thể chứa toàn bộ cấu hình, kể cả khóa thô.
            details = []
            for item in error.errors(include_input=False, include_url=False):
                detail = InitErrorDetails(
                    type=item["type"], loc=item["loc"], input=None
                )
                if "ctx" in item:
                    detail["ctx"] = item["ctx"]
                details.append(detail)
            safe_error = ValidationError.from_exception_data(
                error.title, details, hide_input=True
            )
        raise safe_error


def load_settings(*, env_file: str | Path | None = ".env") -> Settings:
    """F10.1 — Đọc mới cấu hình khi gọi; dùng `env_file=None` để bỏ qua dotenv."""
    # mypy không thấy tham số _env_file của BaseSettings trong chữ ký tự sinh.
    return Settings(_env_file=env_file)  # type: ignore[call-arg]
