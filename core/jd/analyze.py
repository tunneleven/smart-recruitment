"""F4.2–F4.3 — Tách yêu cầu, xác minh trích dẫn và chuẩn hóa kỹ năng."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints
from pydantic.config import JsonDict
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from core.db.models import JDAnalysis, JDRequirement, JobDescription
from core.explain.verify import MIN_QUOTE_LENGTH, verify_quote
from core.extraction.normalize_skills import normalize_skills, skill_labels
from core.llm.client import (
    OLLAMA_FORMAT_KEY,
    CompletionTransport,
    LLMResult,
    complete_json,
)
from core.models.embedding import Embedder
from core.schemas import JDRequirements
from core.skills.taxonomy import SkillTaxonomy

Priority = Literal["must", "nice"]
RequirementType = Literal[
    "skill", "experience", "education", "language", "certification", "other"
]


# Schema rút gọn mà Ollama biên dịch được: giữ model đúng cấu trúc danh sách và chặn
# danh sách dài vô ích khi JD có nhiều đoạn giới thiệu công ty.
_MAX_REQUIREMENTS = 25
_OLLAMA_FORMAT: JsonDict = {
    "type": "object",
    "properties": {
        "requirements": {
            "type": "array",
            "minItems": 1,
            "maxItems": _MAX_REQUIREMENTS,
            "items": {
                "type": "object",
                "properties": {
                    "req_id": {"type": "string"},
                    "type": {"type": "string", "enum": [*get_args(RequirementType)]},
                    "text": {"type": "string"},
                    "source_quote": {"type": "string"},
                    "min_years": {"type": ["number", "null"]},
                    "priority": {"type": "string", "enum": [*get_args(Priority)]},
                },
                "required": [
                    "req_id",
                    "type",
                    "text",
                    "source_quote",
                    "min_years",
                    "priority",
                ],
            },
        }
    },
    "required": ["requirements"],
}


class RawJDRequirement(BaseModel):
    """F4.2 — Cấu trúc P-JD gốc, không chứa trường do hệ thống suy ra."""

    model_config = ConfigDict(extra="forbid", strict=True)
    req_id: Annotated[str, StringConstraints(pattern=r"^r[0-9]+$")]
    type: RequirementType
    text: Annotated[str, StringConstraints(min_length=3)]
    source_quote: str
    min_years: float | None
    priority: Priority


class RawJDAnalysis(BaseModel):
    """F4.2 — JSON nguyên bản từ P-JD trước kiểm tra bằng chứng."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        json_schema_extra={OLLAMA_FORMAT_KEY: _OLLAMA_FORMAT},
    )
    requirements: list[RawJDRequirement] = Field(min_length=1)


class JDAnalysisMeta(BaseModel):
    """F10.2 — Metadata lượt phân tích nằm ngoài dữ liệu JD công khai."""

    model_config = ConfigDict(frozen=True)
    prompt_version: str
    model: str
    created_at: datetime


class JDAnalysisResult(BaseModel):
    """F4.2, F10.2 — Dữ liệu JD và provenance trả riêng."""

    data: JDRequirements
    meta: JDAnalysisMeta
    # Thuộc tính riêng: không đổi hình dạng phản hồi API.
    _prompt_hash: str = PrivateAttr(default="")

    @property
    def prompt_hash(self) -> str:
        """F10.2 — Hash của đúng prompt đã gửi trong lượt này."""
        return self._prompt_hash


class JDAnalysisError(ValueError):
    """F4.2 — Lỗi nghiệp vụ phân tích JD có mã ổn định."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


_ELLIPSIS = re.compile(r"\s*(?:\.{3,}|…)\s*")


def _expand_elided_quote(quote: str, text: str) -> str:
    """F4.2 — "Tối thiểu ... Python" → đoạn nguyên văn trên một dòng của JD.

    Model hay rút gọn trích dẫn bằng dấu ba chấm. Chỉ mở rộng khi mọi phần đều có
    nguyên văn, đúng thứ tự, trong đúng một dòng; nếu không thì giữ nguyên để
    `verify_quote` loại như thường.
    """
    pieces = _ELLIPSIS.split(quote.strip())
    parts = [part for part in pieces if part]
    # "Tối thiểu ...": chỉ có phần đầu, lấy đến hết câu.
    open_end = len(pieces) > 1 and bool(pieces[0]) and not pieces[-1]
    if not parts or (len(parts) < 2 and not open_end):
        return quote
    pattern = re.compile(
        r"(?<!\w)"
        + r".*?".join(re.escape(part) for part in parts)
        + (r"(?!\w).*?(?=[.;!?](?:\s|$)|$)" if open_end else r"(?!\w)"),
        re.IGNORECASE,
    )
    found = [match[0] for line in text.splitlines() if (match := pattern.search(line))]
    return found[0] if len(found) == 1 else quote


def _find_source_quote(
    quote: str, text: str, threshold: float, *, requirement: str = ""
) -> str | None:
    """F4.2 — Đoạn nguyên văn của JD ứng với trích dẫn, None nếu không xác minh được.

    `verify_quote` loại mọi trích dẫn dưới 8 ký tự vì quá ngắn để làm bằng chứng
    trong CV. Ở JD, "Git" hay "C#" là cách nêu yêu cầu hợp lệ, nên trích dẫn ngắn
    được nhận khi khớp trọn từ; tên một, hai ký tự ("Go", "R") phải đúng cả hoa thường.
    """
    # `requirement` là câu yêu cầu model viết: nếu chính nó có nguyên văn trong JD thì
    # nó là bằng chứng, dù trường trích dẫn bị cắt cụt.
    for candidate in (_expand_elided_quote(quote, text), requirement):
        match = verify_quote(candidate, text, threshold)
        if match.verified and match.start is not None and match.end is not None:
            return text[match.start : match.end]
    short = quote.strip()
    if 0 < len(short) < MIN_QUOTE_LENGTH and any(char.isalnum() for char in short):
        exact = re.search(
            r"(?<!\w)" + re.escape(short) + r"(?![\w+#])",
            text,
            re.IGNORECASE if len(short) > 2 else 0,
        )
        if exact is not None:
            return exact[0]
    return None


def _skill_mentions(text: str, taxonomy: SkillTaxonomy) -> list[str]:
    mentions: list[tuple[int, int, str]] = []
    for skill in taxonomy.list_skills():
        for label, _ in skill_labels(skill):
            pattern = re.compile(
                r"(?<!\w)" + re.escape(label) + r"(?!\w)", re.IGNORECASE
            )
            mentions.extend(
                (match.start(), match.end(), label) for match in pattern.finditer(text)
            )
    mentions.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2].casefold()))
    selected: list[str] = []
    occupied: list[tuple[int, int]] = []
    for start, end, label in mentions:
        if any(
            start < other_end and end > other_start
            for other_start, other_end in occupied
        ):
            continue
        selected.append(label)
        occupied.append((start, end))
    return selected


def _skill_ids(
    requirement: RawJDRequirement,
    taxonomy: SkillTaxonomy,
    embedder: Embedder | None,
) -> tuple[str | None, list[str]]:
    if requirement.type not in ("skill", "experience"):
        return None, []
    names = _skill_mentions(requirement.text, taxonomy)
    if not names and requirement.type == "experience":
        return None, []
    if not names:
        names = [requirement.text]
    matches = normalize_skills(
        names,
        taxonomy=taxonomy,
        embedder=embedder,
    )
    skill_ids = list(dict.fromkeys(item.skill_id for item in matches if item.skill_id))
    return (skill_ids[0], skill_ids[1:]) if skill_ids else (None, [])


def analyze_jd(
    jd_id: str,
    *,
    sessions: sessionmaker[Session],
    taxonomy: SkillTaxonomy,
    settings: Settings,
    transport: CompletionTransport | None = None,
    embedder: Embedder | None = None,
    expected_input: tuple[str | None, str] | None = None,
) -> JDAnalysisResult:
    """F4.2–F4.3, F10.2 — Tách, xác minh và chuẩn hóa yêu cầu JD.

    Nếu có `expected_input` (title, text), dừng trước khi gọi model khi bản nháp
    không còn đúng đầu vào đó.
    """
    with sessions() as session:
        jd = session.get(JobDescription, (jd_id, 0))
        if jd is None:
            raise JDAnalysisError("jd_not_found")
        title, text = jd.title, jd.text
    # So trên chính lần đọc tạo đầu vào model, không đọc lại.
    if expected_input is not None and (title, text) != expected_input:
        raise JDAnalysisError("jd_input_changed")

    result: LLMResult[RawJDAnalysis] = complete_json(
        "jd_analysis",
        {"jd_text": text},
        RawJDAnalysis,
        settings=settings,
        source=None,
        transport=transport,
    )
    req_ids = [item.req_id for item in result.data.requirements]
    if len(req_ids) != len(set(req_ids)):
        raise JDAnalysisError("duplicate_req_id")

    verified: list[dict[str, object]] = []
    warnings: list[dict[str, str]] = []
    for raw in result.data.requirements:
        source_quote = _find_source_quote(
            raw.source_quote,
            text,
            settings.citation_fuzz_threshold,
            requirement=raw.text,
        )
        if source_quote is None:
            warnings.append(
                {
                    "req_id": raw.req_id,
                    "reason": "source_quote_not_found",
                    "message": "Trích dẫn không được xác minh trong JD; yêu cầu đã bỏ qua.",
                }
            )
            continue
        skill_id, alt_skill_ids = _skill_ids(raw, taxonomy, embedder)
        weight = 3 if raw.priority == "must" else 1
        verified.append(
            {
                **raw.model_dump(),
                # "3 năm Python": model hay gán experience, nhưng có kỹ năng cụ thể.
                "type": "skill" if skill_id is not None else raw.type,
                "source_quote": source_quote,
                "skill_id": skill_id,
                "alt_skill_ids": alt_skill_ids,
                "weight": weight,
                "excluded_reason": None,
            }
        )
        if raw.type == "skill" and skill_id is None:
            warnings.append(
                {
                    "req_id": raw.req_id,
                    "reason": "skill_not_in_taxonomy",
                    "message": "Kỹ năng chưa có trong từ điển.",
                }
            )
    if not verified:
        raise JDAnalysisError("no_verified_requirements")

    data = JDRequirements.model_validate(
        {
            "jd_id": jd_id,
            "version": 0,
            "title": title,
            "requirements": verified,
            "warnings": warnings,
        }
    )
    created_at = datetime.now(UTC)
    with sessions.begin() as session:
        if session.get(JobDescription, (jd_id, 0)) is None:
            raise JDAnalysisError("jd_not_found")
        session.execute(
            delete(JDRequirement).where(
                JDRequirement.jd_id == jd_id, JDRequirement.version == 0
            )
        )
        session.add_all(
            JDRequirement(
                jd_id=jd_id,
                version=0,
                req_id=item.req_id,
                type=item.type,
                text=item.text,
                source_quote=item.source_quote,
                skill_id=item.skill_id,
                alt_skill_ids=item.alt_skill_ids,
                min_years=item.min_years,
                priority=item.priority,
                weight=item.weight,
                excluded_reason=item.excluded_reason,
            )
            for item in data.requirements
        )
        session.add(
            JDAnalysis(
                jd_id=jd_id,
                version=0,
                prompt_version=result.prompt_version,
                model=result.model,
                created_at=created_at,
            )
        )
    analysis = JDAnalysisResult(
        data=data,
        meta=JDAnalysisMeta(
            prompt_version=result.prompt_version,
            model=result.model,
            created_at=created_at,
        ),
    )
    analysis._prompt_hash = result.prompt_hash
    return analysis


def requirements_for_scoring(data: JDRequirements) -> JDRequirements:
    """F4.6 — Tạo góc nhìn chấm điểm chỉ gồm yêu cầu không bị loại."""
    active = [item for item in data.requirements if item.excluded_reason is None]
    if not active:
        raise JDAnalysisError("no_scoring_requirements")
    return data.model_copy(update={"requirements": active})
