"""T02 — Model Pydantic theo JSON Schema trong thư mục schemas/."""

import re
from datetime import datetime
from typing import Annotated, Any, Generic, Literal, Self, TypeVar

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

T = TypeVar("T")


def _reject_null(value: object) -> object:
    if value is None:
        raise ValueError("Có thể bỏ trường này, nhưng không được điền null")
    return value


def _json_integer(value: object) -> object:
    # JSON Schema xem số không có phần lẻ (vd. 2.0) là integer.
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _check_timestamp(value: str) -> str:
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt](?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
        r"(?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value,
    ):
        raise ValueError("Ngày giờ phải có định dạng RFC 3339")
    datetime.fromisoformat(value.upper())
    return value


Omittable = Annotated[T | None, BeforeValidator(_reject_null)]
Integer = Annotated[int, BeforeValidator(_json_integer)]
NonNegativeInt = Annotated[Integer, Field(ge=0)]
PositiveInt = Annotated[Integer, Field(ge=1)]
NonNegativeNumber = Annotated[float, Field(ge=0)]
UnitScore = Annotated[float, Field(ge=0, le=1)]
RubricScore = Annotated[Integer, Field(ge=0, le=3)]
Weight = Annotated[Integer, Field(ge=1, le=3)]
NonEmptyString = Annotated[str, StringConstraints(min_length=1)]
YearMonth = Annotated[str, StringConstraints(pattern=r"^(\d{4}(-\d{2})?|present)$")]
Timestamp = Annotated[str, AfterValidator(_check_timestamp)]
Method = Literal["tfidf", "dense", "hybrid_ce", "hybrid_ce_llm", "hybrid_ce_llm_api"]
Split = Literal["train", "val", "test"]
Priority = Literal["must", "nice"]
RubricStatus = Literal["met", "mostly_met", "partial", "missing"]
RequirementFlag = Literal["unverified_evidence", "llm_incomplete"]
MatchFlag = Literal[
    "missing_must_have",
    "unverified_evidence",
    "extraction_fallback",
    "llm_failed",
    "llm_incomplete",
    "years_unknown",
]


class _SchemaModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    # Không khai kiểu trả về ở đây để Pydantic giữ schema của từng trường.
    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler):
        data: dict[str, Any] = handler(self)
        # Giữ null được gửi tường minh; không biến trường vắng mặt thành null.
        for name in type(self).model_fields.keys() - self.model_fields_set:
            if name in data and data[name] is None:
                del data[name]
        return data


class _OpenModel(_SchemaModel):
    # Các object không đặt additionalProperties=false phải giữ cả khóa mở rộng.
    model_config = ConfigDict(extra="allow")


class _ExtractedItem(_SchemaModel):
    evidence: NonEmptyString
    unverified: bool = False


class _CVSkill(_ExtractedItem):
    raw: NonEmptyString
    skill_id: str | None = None
    match_type: Literal["exact", "synonym", "fuzzy", "embedding"] | None = None
    confidence: UnitScore | None = None
    years: NonNegativeNumber | None = None
    level: Literal["beginner", "intermediate", "advanced", "expert"] | None = None


class _CVExperience(_ExtractedItem):
    title: str
    company_type: str | None = None
    start: YearMonth | None = None
    end: YearMonth | None = None
    skills_used: Omittable[list[str]] = None


class _CVEducation(_ExtractedItem):
    degree: Literal[
        "high_school", "college", "bachelor", "engineer", "master", "phd", "other"
    ]
    major: str | None = None
    institution: str | None = None
    end: YearMonth | None = None


class _CVCertification(_ExtractedItem):
    name: str
    year: str | None = None


class _CVLanguage(_ExtractedItem):
    name: str
    level: str | None = None


class _CVProject(_ExtractedItem):
    name: str
    skills_used: Omittable[list[str]] = None


class ExtractedCV(_SchemaModel):
    """F2.1–F2.6 — Dữ liệu trích xuất từ CV đã ẩn danh."""

    cv_id: Annotated[str, StringConstraints(pattern=r"^cv_[0-9a-f]{8}$")]
    headline: str | None = None
    total_years: Annotated[float, Field(ge=0, le=60)] | None = None
    years_by_skill: Omittable[dict[str, NonNegativeNumber]] = None
    skills: list[_CVSkill]
    experiences: list[_CVExperience]
    education: list[_CVEducation]
    certifications: list[_CVCertification]
    languages: list[_CVLanguage]
    projects: list[_CVProject]


class _JDRequirement(_SchemaModel):
    req_id: Annotated[str, StringConstraints(pattern=r"^r[0-9]+$")]
    type: Literal[
        "skill", "experience", "education", "language", "certification", "other"
    ]
    text: Annotated[str, StringConstraints(min_length=3)]
    source_quote: str
    skill_id: str | None = None
    alt_skill_ids: list[str] = Field(default_factory=list)
    min_years: NonNegativeNumber | None = None
    priority: Priority
    weight: Omittable[Weight] = None
    excluded_reason: (
        Literal["age", "gender", "appearance", "marital_status", "religion", "hometown"]
        | None
    ) = None


class _JDWarning(_OpenModel):
    req_id: str
    reason: str
    message: Omittable[str] = None


class JDRequirements(_SchemaModel):
    """F4.2–F4.6 — Yêu cầu JD trước và sau chuẩn hóa."""

    jd_id: str
    version: NonNegativeInt
    title: str | None = None
    requirements: Annotated[list[_JDRequirement], Field(min_length=1)]
    warnings: Omittable[list[_JDWarning]] = None


class _RerankEvidence(_SchemaModel):
    chunk_id: str
    quote: NonEmptyString


class _RerankRequirement(_SchemaModel):
    req_id: str
    score: RubricScore
    status: RubricStatus
    evidence: list[_RerankEvidence]
    reason: Annotated[str, StringConstraints(max_length=400)]


class RerankLLMOutput(_SchemaModel):
    """F5.7 — Kết quả chấm rubric trước khi xác minh trích dẫn."""

    requirements: list[_RerankRequirement]


class _StageScores(_SchemaModel):
    tfidf: float | None = None
    bm25: float | None = None
    dense: float | None = None
    rrf: float | None = None
    cross_encoder: float | None = None
    llm: float | None = None


class _MatchEvidence(_SchemaModel):
    chunk_id: str | None = None
    quote: str
    verified: bool
    match_score: float | None = None
    start: NonNegativeInt | None = None
    end: NonNegativeInt | None = None


class _MatchRequirement(_SchemaModel):
    req_id: str
    requirement: str
    priority: Priority
    weight: Weight
    score: RubricScore | None
    status: RubricStatus | None
    ce_score: float | None = None
    evidence: list[_MatchEvidence]
    reason: str | None = None
    flags: Omittable[list[RequirementFlag]] = None


class RelatedMatch(_OpenModel):
    """F6.3 — Kỹ năng gần với một yêu cầu còn thiếu."""

    required: Omittable[str] = None
    found: Omittable[str] = None
    relation: Omittable[str] = None


class MatchResult(_SchemaModel):
    """F5.8, F6.1–F6.3 — Kết quả một CV trong một lượt sàng lọc."""

    run_id: str
    cv_id: str
    method: Method
    jd_id: Omittable[str] = None
    jd_version: Omittable[PositiveInt] = None
    rank: PositiveInt
    final_score: UnitScore
    stage_scores: _StageScores
    requirements: list[_MatchRequirement]
    matched_skills: Omittable[list[str]] = None
    related_matches: Omittable[list[RelatedMatch]] = None
    missing_skills: Omittable[list[str]] = None
    flags: list[MatchFlag]
    missing_must_have_ids: Omittable[list[str]] = None
    summary: str | None = None
    models: Omittable[dict[str, str]] = None
    prompt_version: str | None = None

    @field_validator("flags")
    @classmethod
    def _unique_flags(cls, value: list[MatchFlag]) -> list[MatchFlag]:
        if len(value) != len(set(value)):
            raise ValueError("flags không được có phần tử trùng lặp")
        return value


class _QASource(_SchemaModel):
    cv_id: str
    chunk_id: str


class _QAClaim(_SchemaModel):
    text: str
    quote: str | None = None
    sources: Annotated[list[_QASource], Field(min_length=1)]


class _QAEvidence(_SchemaModel):
    chunk_id: str
    quote: str


class QAMatch(_SchemaModel):
    """F7.7 — Một CV có đủ điều kiện khi quét toàn kho, kèm trích dẫn nguyên văn."""

    cv_id: str
    # Chỉ được trống khi verdict là estimated và CV không ghi mốc thời gian.
    evidence: list[_QAEvidence]
    # Ước lượng của hệ thống (F2.4, F2.6); None là CV không cho biết.
    total_years: float | None = None
    # F7.8 — LLM xác nhận, chỉ nhắc tới, hoặc chưa kiểm tra; estimated (F7.7): câu
    # chỉ hỏi số năm, xếp theo số năm ước lượng, LLM không đọc.
    verdict: Literal["confirmed", "mentioned", "unchecked", "estimated"] = "unchecked"


class QAAnswer(_SchemaModel):
    """F7.3, F7.4, F7.7 — Câu trả lời hỏi đáp kèm nguồn."""

    status: Literal["answered", "not_found", "refused"]
    answer: str
    claims: list[_QAClaim]
    candidates: Omittable[list[str]] = None
    matches: Omittable[list[QAMatch]] = None
    scanned_cvs: Omittable[int] = None
    refusal_reason: str | None = None
    prompt_version: str | None = None


class Label(_SchemaModel):
    """F8.2–F8.7 — Nhãn cặp CV–JD và nguồn gốc nhãn."""

    cv_id: str
    jd_id: str
    annotator: str
    grade: RubricScore
    note: str | None = None
    is_final: bool
    split: Split | None = None
    source: Literal["llm_judge", "public_dataset"]
    original_label: str | None = None
    created_at: Omittable[Timestamp] = None
    model: str | None = None
    prompt_version: str | None = None
    judged_at: Timestamp | None = None
    reason: str | None = None
    resolved_by: str | None = None

    @model_validator(mode="after")
    def _require_judge_provenance(self) -> Self:
        if self.source == "llm_judge" and (
            self.model is None or self.prompt_version is None or self.judged_at is None
        ):
            raise ValueError(
                "llm_judge cần model, prompt_version và judged_at khác null"
            )
        return self


class _RunModels(_OpenModel):
    embedding: Omittable[str] = None
    cross_encoder: Omittable[str] = None
    llm: Omittable[str] = None


class _RunParams(_OpenModel):
    top_n: Omittable[PositiveInt] = None
    top_n_llm: Omittable[PositiveInt] = None
    retrieve_top_chunks: Omittable[Integer] = None
    rrf_k: Omittable[Integer] = None
    bm25_weight: Omittable[NonNegativeNumber] = None
    dense_weight: Omittable[NonNegativeNumber] = None
    use_hyde: Omittable[bool] = None
    use_skill_aliases: Omittable[bool] = None
    verify_citations: Omittable[bool] = None
    must_have_penalty: Omittable[UnitScore] = None
    citation_fuzz_threshold: Omittable[Annotated[Integer, Field(ge=0, le=100)]] = None
    dense_aggregation: Omittable[Literal["max_sim", "mean"]] = None
    llm_rerank_permutations: Omittable[Annotated[Integer, Field(ge=1, le=6)]] = None


class RunConfig(_SchemaModel):
    """F9.1 — Cấu hình thí nghiệm theo JSON Schema."""

    name: str
    dataset: Literal["team_vi", "resume_jd_fit_en", "resume_fit_data_en"]
    split: Split
    method: Method
    models: Omittable[_RunModels] = None
    prompt_versions: Omittable[dict[str, PositiveInt]] = None
    params: Omittable[_RunParams] = None
    seed: Integer
    final: bool = False


class ResultMeta(_SchemaModel):
    """F10.2 — Metadata API của kết quả do LLM sinh ra."""

    prompt_version: Annotated[
        str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]+@[0-9]+$")
    ]
    model: str
    created_at: AwareDatetime

    @field_validator("created_at", mode="before")
    @classmethod
    def _parse_created_at(cls, value: object) -> object:
        if isinstance(value, str):
            return datetime.fromisoformat(_check_timestamp(value).upper())
        return value


class Envelope(_SchemaModel, Generic[T]):
    """F10.2 — Dữ liệu nghiệp vụ và metadata tách riêng trong response API."""

    data: T
    meta: ResultMeta
