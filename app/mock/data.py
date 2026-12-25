"""T60 — Dữ liệu mẫu (giả lập, đã ẩn danh) khớp schemas/*.json cho MOCK=1."""

from typing import Any

CV01 = "cv_0a1b2c01"
CV02 = "cv_0a1b2c02"
CV03 = "cv_0a1b2c03"
CV04 = "cv_0a1b2c04"
CV_SCAN = "cv_0a1b2c05"
CV_DUP = "cv_0a1b2c06"

ANON_TEXTS: dict[str, str] = {
    CV01: """[NAME]
Backend Developer
Email: [EMAIL] | Điện thoại: [PHONE]
Địa chỉ: [ADDRESS]

Kinh nghiệm làm việc
Backend Developer – Công ty TNHH Phần mềm Thanh toán ABC (fintech), 03/2021 – nay
- Thiết kế và phát triển RESTful API cho ví điện tử bằng Python, Django và Django REST Framework.
- Tối ưu truy vấn PostgreSQL, giảm thời gian phản hồi của các API báo cáo.
- Đóng gói và triển khai dịch vụ bằng Docker, cấu hình CI/CD với GitLab CI.
Junior Python Developer – Công ty Cổ phần Công nghệ XYZ, 07/2019 – 02/2021
- Phát triển công cụ nội bộ bằng Python và Flask, lưu trữ dữ liệu trên MySQL.

Học vấn
Kỹ sư Công nghệ thông tin, Đại học Bách khoa Hà Nội, 2014 – 2019

Ngoại ngữ
Tiếng Anh: TOEIC 750, đọc hiểu tài liệu kỹ thuật tốt""",
    CV02: """[NAME]
Frontend Developer
Email: [EMAIL] | Phone: [PHONE]

Work Experience
Frontend Developer, 2021 - present
- Built dashboards with React and TypeScript.
Python Intern, 6 months
- Wrote small REST endpoints with Flask and packaged them with Docker.

Education
B.Sc. in Computer Science, 2021""",
    CV03: """[NAME]
Kế toán tổng hợp
Email: [EMAIL]

Kinh nghiệm làm việc
Kế toán tổng hợp, 2018 – nay
- Lập báo cáo tài chính và quyết toán thuế.

Học vấn
Cử nhân Kế toán, 2018""",
    CV04: """[NAME]
Data Engineer
Email: [EMAIL]

Work Experience
Data Engineer, 2020 - present
- Built Airflow pipelines in Python and SQL on PostgreSQL.
- Containerized jobs with Docker.

Education
B.Eng. in Information Technology, 2020""",
}


_HEADLINES: dict[str, tuple[str, float]] = {
    CV01: ("Backend Developer", 7.4),
    CV02: ("Frontend Developer", 5.0),
    CV03: ("Kế toán tổng hợp", 8.0),
    CV04: ("Data Engineer", 6.0),
}


def extracted(cv_id: str) -> dict[str, Any] | None:
    """F2.1 — Chức danh và số năm mẫu; CV chưa trích xuất thì không có."""
    if cv_id not in _HEADLINES:
        return None
    headline, years = _HEADLINES[cv_id]
    return {"cv_id": cv_id, "headline": headline, "total_years": years}


def cv_row(
    cv_id: str,
    status: str,
    *,
    lang: str | None = "vi",
    flags: list[str] | None = None,
    duplicate_of: str | None = None,
    error: str | None = None,
    anon_text: str | None = None,
) -> dict[str, Any]:
    """T60 — Một bản ghi CV theo hình dạng GET /cvs/{cv_id}."""
    return {
        "cv_id": cv_id,
        "status": status,
        "lang": lang,
        "source": "synthetic",
        "flags": flags or [],
        "duplicate_of": duplicate_of,
        "error": error,
        "anon_text": anon_text,
        "sections": [],
        "created_at": "2026-12-23T10:00:00+00:00",
        "ocr": False,
        "ocr_engine": None,
        "ocr_mean_confidence": None,
    }


def cvs() -> dict[str, dict[str, Any]]:
    """T60 — Kho CV mẫu."""
    rows = [
        cv_row(CV01, "indexed", anon_text=ANON_TEXTS[CV01]),
        cv_row(CV02, "indexed", lang="en", anon_text=ANON_TEXTS[CV02]),
        cv_row(CV03, "indexed", anon_text=ANON_TEXTS[CV03]),
        cv_row(CV04, "indexed", lang="en", anon_text=ANON_TEXTS[CV04]),
        cv_row(CV_SCAN, "needs_ocr", lang=None),
        cv_row(CV_DUP, "duplicate", duplicate_of=CV01),
    ]
    return {row["cv_id"]: row for row in rows}


JD_TEXT = """Lập trình viên Backend Python (Middle)

Yêu cầu
- Tối thiểu 3 năm kinh nghiệm lập trình Python.
- Thành thạo Django hoặc FastAPI.
- Có kinh nghiệm làm việc với PostgreSQL.
- Biết sử dụng Docker để đóng gói và triển khai ứng dụng.
- Có kinh nghiệm thiết kế RESTful API.
- Tốt nghiệp đại học chuyên ngành Công nghệ thông tin hoặc liên quan.

Ưu tiên
- Có kinh nghiệm với Kubernetes.
- Đọc hiểu tài liệu tiếng Anh tốt.
- Ưu tiên ứng viên nam."""


def _requirement(
    req_id: str,
    kind: str,
    text: str,
    skill_id: str | None,
    priority: str,
    *,
    min_years: float | None = None,
    alt: list[str] | None = None,
    excluded: str | None = None,
) -> dict[str, Any]:
    return {
        "req_id": req_id,
        "type": kind,
        "text": text,
        "source_quote": text,
        "skill_id": skill_id,
        "alt_skill_ids": alt or [],
        "min_years": min_years,
        "priority": priority,
        "weight": 3 if priority == "must" else 1,
        "excluded_reason": excluded,
    }


def requirements() -> list[dict[str, Any]]:
    """T60 — Chín yêu cầu mẫu của JD Backend, có một yêu cầu nhạy cảm."""
    return [
        _requirement(
            "r1",
            "skill",
            "Tối thiểu 3 năm kinh nghiệm lập trình Python",
            "python",
            "must",
            min_years=3,
        ),
        _requirement(
            "r2",
            "skill",
            "Thành thạo Django hoặc FastAPI",
            "django",
            "must",
            alt=["fastapi"],
        ),
        _requirement(
            "r3",
            "skill",
            "Có kinh nghiệm làm việc với PostgreSQL",
            "postgresql",
            "must",
        ),
        _requirement(
            "r4", "skill", "Sử dụng Docker để đóng gói và triển khai", "docker", "must"
        ),
        _requirement(
            "r5", "skill", "Có kinh nghiệm thiết kế RESTful API", "rest_api", "must"
        ),
        _requirement(
            "r6",
            "education",
            "Tốt nghiệp đại học ngành CNTT hoặc liên quan",
            None,
            "must",
        ),
        _requirement("r7", "skill", "Có kinh nghiệm Kubernetes", "kubernetes", "nice"),
        _requirement("r8", "language", "Đọc hiểu tài liệu tiếng Anh tốt", None, "nice"),
        _requirement(
            "r9",
            "other",
            "Ưu tiên ứng viên nam",
            None,
            "nice",
            excluded="gender",
        ),
    ]


def skills() -> list[dict[str, Any]]:
    """T60 — Từ điển kỹ năng mẫu."""

    def skill(
        skill_id: str,
        name: str,
        category: str,
        aliases: list[str],
        parent: str | None = None,
    ) -> dict[str, Any]:
        return {
            "skill_id": skill_id,
            "name": name,
            "category": category,
            "aliases": aliases,
            "parent_id": parent,
            "related_ids": [],
            "lang_aliases": {},
        }

    return [
        skill("python", "Python", "language", ["python3"]),
        skill("django", "Django", "framework", ["django rest framework"], "python"),
        skill("fastapi", "FastAPI", "framework", [], "python"),
        skill("postgresql", "PostgreSQL", "database", ["postgres"]),
        skill("docker", "Docker", "devops", []),
        skill("kubernetes", "Kubernetes", "devops", ["k8s"]),
        skill("rest_api", "RESTful API", "concept", ["rest"]),
        skill("react", "React", "library", ["reactjs"]),
    ]


# Mỗi mục: req_id -> (điểm 0–3, trích dẫn, đã xác minh, nhận xét)
_Judgement = tuple[int, str | None, bool, str]
_RUBRIC: dict[str, dict[str, _Judgement]] = {
    CV01: {
        "r1": (
            3,
            "Junior Python Developer – Công ty Cổ phần Công nghệ XYZ",
            True,
            "Làm Python qua hai vị trí từ 07/2019.",
        ),
        "r2": (
            3,
            "bằng Python, Django và Django REST Framework",
            True,
            "Dùng Django trong công việc chính.",
        ),
        "r3": (3, "Tối ưu truy vấn PostgreSQL", True, "Làm việc với PostgreSQL."),
        "r4": (3, "Đóng gói và triển khai dịch vụ bằng Docker", True, "Dùng Docker."),
        "r5": (3, "Thiết kế và phát triển RESTful API", True, "Thiết kế REST API."),
        "r6": (3, "Kỹ sư Công nghệ thông tin", True, "Có bằng kỹ sư CNTT."),
        "r7": (0, None, False, "Không thấy đề cập Kubernetes."),
        "r8": (2, "đọc hiểu tài liệu kỹ thuật tốt", True, "Có TOEIC 750."),
    },
    CV04: {
        "r1": (3, "Built Airflow pipelines in Python", True, "Dùng Python từ 2020."),
        "r2": (0, None, False, "Không thấy Django hoặc FastAPI."),
        "r3": (3, "SQL on PostgreSQL", True, "Làm việc với PostgreSQL."),
        "r4": (2, "Containerized jobs with Docker", True, "Có dùng Docker."),
        "r5": (0, "Designed public REST APIs", False, "Trích dẫn không có trong CV."),
        "r6": (3, "B.Eng. in Information Technology", True, "Đúng ngành."),
        "r7": (0, None, False, "Không thấy đề cập."),
        "r8": (2, "Built Airflow pipelines", True, "CV viết bằng tiếng Anh."),
    },
    CV02: {
        "r1": (1, "Python Intern, 6 months", True, "Chỉ thực tập 6 tháng."),
        "r2": (1, "small REST endpoints with Flask", True, "Dùng Flask, chưa Django."),
        "r3": (0, None, False, "Không thấy PostgreSQL."),
        "r4": (2, "packaged them with Docker", True, "Có dùng Docker."),
        "r5": (1, "Wrote small REST endpoints", True, "Kinh nghiệm API còn ít."),
        "r6": (3, "B.Sc. in Computer Science", True, "Đúng ngành."),
        "r7": (0, None, False, "Không thấy đề cập."),
        "r8": (3, "Built dashboards with React", True, "CV viết bằng tiếng Anh."),
    },
    CV03: {
        "r1": (0, None, False, "Không có kinh nghiệm lập trình."),
        "r2": (0, None, False, "Không thấy."),
        "r3": (0, None, False, "Không thấy."),
        "r4": (0, None, False, "Không thấy."),
        "r5": (0, None, False, "Không thấy."),
        "r6": (0, None, False, "Bằng Kế toán, không liên quan."),
        "r7": (0, None, False, "Không thấy."),
        "r8": (0, None, False, "Không thấy."),
    },
}
_SKILLS_FOUND = {
    CV01: ["python", "django", "postgresql", "docker", "rest_api"],
    CV02: ["docker", "rest_api"],
    CV03: [],
    CV04: ["python", "postgresql", "docker"],
}
_JD_SKILLS = ["python", "django", "postgresql", "docker", "rest_api", "kubernetes"]
_STATUS = {0: "missing", 1: "partial", 2: "mostly_met", 3: "met"}
_SCORES = {
    "tfidf": {CV01: 0.71, CV04: 0.55, CV02: 0.41, CV03: 0.08},
    "dense": {CV01: 0.82, CV04: 0.69, CV02: 0.57, CV03: 0.21},
    "hybrid_ce": {CV01: 0.90, CV04: 0.64, CV02: 0.46, CV03: 0.05},
    "hybrid_ce_llm": {CV01: 0.93, CV04: 0.49, CV02: 0.33, CV03: 0.00},
}
_SCORES["hybrid_ce_llm_api"] = _SCORES["hybrid_ce_llm"]
_LLM_METHODS = {"hybrid_ce_llm", "hybrid_ce_llm_api"}


def match_result(
    run_id: str, cv_id: str, method: str, rank: int, jd_id: str, version: int
) -> dict[str, Any]:
    """T61 — MatchResult mẫu theo schemas/match_result.schema.json."""
    score = _SCORES[method].get(cv_id, 0.1)
    found = _SKILLS_FOUND.get(cv_id, [])
    missing = [skill for skill in _JD_SKILLS if skill not in found]
    rows: list[dict[str, Any]] = []
    missing_must: list[str] = []
    flags: list[str] = []
    for requirement in requirements():
        if requirement["excluded_reason"] is not None:
            continue
        points, quote, verified, reason = _RUBRIC.get(cv_id, {}).get(
            requirement["req_id"], (0, None, False, "Không thấy.")
        )
        if requirement["priority"] == "must" and points == 0:
            missing_must.append(requirement["req_id"])
        if method not in _LLM_METHODS:
            continue
        evidence = (
            [
                {
                    "chunk_id": f"{cv_id}#1",
                    "quote": quote,
                    "verified": verified,
                    "match_score": 100.0 if verified else 42.0,
                    "start": None,
                    "end": None,
                }
            ]
            if quote
            else []
        )
        unverified = quote is not None and not verified
        if unverified:
            flags.append("unverified_evidence")
        rows.append(
            {
                "req_id": requirement["req_id"],
                "requirement": requirement["text"],
                "priority": requirement["priority"],
                "weight": requirement["weight"],
                "score": points,
                "status": _STATUS[points],
                "ce_score": None,
                "evidence": evidence,
                "reason": reason,
                "flags": ["unverified_evidence"] if unverified else [],
            }
        )
    if missing_must:
        flags.insert(0, "missing_must_have")
    stage = {"tfidf": "tfidf", "dense": "dense", "hybrid_ce": "cross_encoder"}
    llm = method in _LLM_METHODS
    return {
        "run_id": run_id,
        "cv_id": cv_id,
        "method": method,
        "jd_id": jd_id,
        "jd_version": version,
        "rank": rank,
        "final_score": score,
        "stage_scores": {stage.get(method, "llm"): score},
        "requirements": rows,
        "matched_skills": found,
        "related_matches": (
            [{"required": "python", "found": "django", "relation": "child"}]
            if cv_id == CV01
            else []
        ),
        "missing_skills": missing,
        "flags": list(dict.fromkeys(flags)),
        "missing_must_have_ids": missing_must,
        "summary": None,
        "models": {"llm": "mo-hinh-mau"} if llm else {},
        "prompt_version": "rerank@1" if llm else None,
    }


def ranking(method: str, cv_ids: list[str]) -> list[str]:
    """T61 — Thứ tự mẫu: điểm giảm dần, rồi cv_id."""
    return sorted(cv_ids, key=lambda cv_id: (-_SCORES[method].get(cv_id, 0.1), cv_id))


def reports() -> dict[str, str]:
    """T63 — Bảng báo cáo mẫu (số bịa để minh họa, không phải thực nghiệm)."""
    header = (
        "Dataset,Phương pháp,P@5,P@10,nDCG@10,MRR,Recall@N,Faithfulness,Δrank,"
        "Giây/CV,Token/CV,Chi phí/CV"
    )
    rows = [
        (
            'D1,M-A TF-IDF,"0.40 [—, —]","0.35 [—, —]","0.51 [0.45, 0.57]",'
            '"0.55 [—, —]",—,—,—,—,"0 [—, —]","0 [—, —]"'
        ),
        (
            'D1,M-B Embedding,"0.48 [—, —]","0.42 [—, —]","0.60 [0.54, 0.66]",'
            '"0.63 [—, —]",—,—,—,—,"0 [—, —]","0 [—, —]"'
        ),
    ]
    return {
        "comparison.csv": "\n".join([header, *rows]) + "\n",
        "bias.csv": "Nhóm,Δscore trung bình,Δrank trung bình,Δrank lớn nhất,"
        "Tỷ lệ rò rỉ tên\nTên mẫu nhóm 1,0.00,0.0,0,0.00\n",
        "errors.csv": "jd_id,cv_id,label,rank,cause\njd_mau,cv_0a1b2c04,3,12,synonym\n",
    }
