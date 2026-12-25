"""T60 — Giả lập các endpoint trong docs/API.md, chạy trong tiến trình Streamlit."""

import copy
import csv
import io
import json as json_lib
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

import httpx

from app import client
from app import reports as report_files
from app.mock import data

METHODS = ("tfidf", "dense", "hybrid_ce", "hybrid_ce_llm")
_SENSITIVE = re.compile(
    r"(?i)\b(nữ|nam giới|ứng viên nam|tuổi|tôn giáo|quê quán|hôn nhân|mang thai)\b"
)


class _MockError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status = status
        self.code = code
        super().__init__(code)


class MockState:
    """T60 — Trạng thái giả của một tiến trình; `reset()` trả về ban đầu."""

    def __init__(self) -> None:
        self.cvs = data.cvs()
        self.jds: dict[str, dict[str, Any]] = {
            "jd_1": {
                "title": "Lập trình viên Backend Python (Middle)",
                "text": data.JD_TEXT,
                "versions": {0: data.requirements()},
            }
        }
        self.skills = {row["skill_id"]: row for row in data.skills()}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.feedback: dict[tuple[str, str], dict[str, Any]] = {}
        self.chats: dict[str, dict[str, Any]] = {}
        self.sequence = 0

    def next_id(self) -> int:
        """T60 — Số thứ tự tăng dần cho ID giả."""
        self.sequence += 1
        return self.sequence


STATE = MockState()


def reset() -> None:
    """T60 — Khôi phục dữ liệu mẫu ban đầu."""
    global STATE
    STATE = MockState()


def _job(
    kind: str, result_ref: str, finish: Callable[[], None] | None = None
) -> dict[str, Any]:
    job_id = f"job_mock_{STATE.next_id()}"
    STATE.jobs[job_id] = {
        "type": kind,
        "polls": 0,
        "result_ref": result_ref,
        "finish": finish,
    }
    return {"job_id": job_id, "status": "queued"}


def _get_job(job_id: str) -> dict[str, Any]:
    job = STATE.jobs.get(job_id)
    if job is None:
        raise _MockError(404, "job_not_found")
    job["polls"] += 1
    done = job["polls"] >= 2
    if done and job["finish"] is not None:
        job["finish"]()
        job["finish"] = None
    return {
        "job_id": job_id,
        "type": job["type"],
        "status": "done" if done else "running",
        "progress": 1 if done else 0.5,
        "result_ref": job["result_ref"] if done else None,
        "error": None,
    }


def _page(items: list[Any], params: Mapping[str, Any]) -> dict[str, Any]:
    offset = int(params.get("offset", 0))
    limit = int(params.get("limit", 50))
    return {"items": items[offset : offset + limit], "total": len(items)}


def _cv(cv_id: str) -> dict[str, Any]:
    row = STATE.cvs.get(cv_id)
    if row is None:
        raise _MockError(404, "cv_not_found")
    return row


def _upload(files: Sequence[tuple[str, tuple[str, bytes]]]) -> dict[str, Any]:
    results, pending = [], []
    for index, (_, (name, body)) in enumerate(files, start=1):
        suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
        safe = f"file_{index}{suffix if suffix in {'.pdf', '.docx'} else '.bin'}"
        error = None
        if suffix not in {".pdf", ".docx"}:
            error = "unsupported_format"
        elif not body:
            error = "empty_file"
        if error:
            results.append(
                {"filename": safe, "cv_id": None, "status": "rejected", "error": error}
            )
            continue
        cv_id = f"cv_{0xA0000000 + STATE.next_id():08x}"
        STATE.cvs[cv_id] = data.cv_row(cv_id, "uploaded", lang=None)
        final = "needs_ocr" if "scan" in name.lower() else "indexed"
        pending.append((cv_id, final))
        results.append(
            {"filename": safe, "cv_id": cv_id, "status": "uploaded", "error": None}
        )

    def finish() -> None:
        for cv_id, status in pending:
            if cv_id in STATE.cvs:
                STATE.cvs[cv_id]["status"] = status
                if status == "indexed":
                    STATE.cvs[cv_id]["lang"] = "vi"
                    STATE.cvs[cv_id]["anon_text"] = (
                        "[NAME]\nCV mẫu được tạo trong chế độ MOCK; nội dung tệp "
                        "không được đọc."
                    )

    job = _job("cv_ingestion", "cvs", finish)
    return {"job_id": job["job_id"], "files": results}


def _jd(jd_id: str) -> dict[str, Any]:
    jd = STATE.jds.get(jd_id)
    if jd is None:
        raise _MockError(404, "jd_not_found")
    return jd


def _jd_record(jd_id: str) -> dict[str, Any]:
    jd = _jd(jd_id)
    return {
        "jd_id": jd_id,
        "version": 0,
        "title": jd["title"],
        "text": jd["text"],
        "locked_at": None,
    }


def _jd_payload(jd_id: str, version: int) -> dict[str, Any]:
    jd = _jd(jd_id)
    rows = jd["versions"].get(version)
    if not rows:
        raise _MockError(422, "no_requirements")
    payload: dict[str, Any] = {
        "jd_id": jd_id,
        "version": version,
        "title": jd["title"],
        "requirements": copy.deepcopy(rows),
    }
    warnings = [
        {
            "req_id": row["req_id"],
            "reason": row["excluded_reason"],
            "message": "Yêu cầu nhạy cảm không được dùng để chấm điểm.",
        }
        for row in rows
        if row.get("excluded_reason")
    ]
    if warnings:
        payload["warnings"] = warnings
    return payload


def _create_jd(
    json: Any, data_: Mapping[str, str] | None, files: Any
) -> dict[str, Any]:
    if files:
        name, content = files[0][1]
        title = (data_ or {}).get("title") or name.rsplit(".", 1)[0]
        text = content.decode("utf-8", errors="replace")
    else:
        title, text = json.get("title"), json["text"]
    if len(text.strip()) < 100:
        raise _MockError(422, "jd_too_short")
    jd_id = f"jd_mock_{STATE.next_id()}"
    STATE.jds[jd_id] = {"title": title, "text": text, "versions": {}}
    return _jd_record(jd_id)


_RUN_KEYS = (
    "jd_id",
    "jd_version",
    "N",
    "k",
    "duration_s",
    "filters",
    "selected_cvs",
)


def _runs(params: Mapping[str, Any]) -> dict[str, Any]:
    """F5.8 — Lượt đã lưu, mới nhất trước; ẩn lượt con của `all`."""
    children = {
        run_id for run in STATE.runs.values() for run_id in run.get("runs", {}).values()
    }
    rows = [
        {
            **{key: run[key] for key in ("run_id", "method", *_RUN_KEYS)},
            "jd_title": STATE.jds[run["jd_id"]]["title"],
            "result_count": len(run.get("results", [])),
            "started_at": "2026-12-23T10:00:00+00:00",
        }
        for run in reversed(STATE.runs.values())
        if run["run_id"] not in children
        and params.get("jd_id") in (None, run["jd_id"])
        and params.get("method") in (None, run["method"])
    ]
    return _page(rows, params)


def _screen(body: dict[str, Any]) -> dict[str, Any]:
    jd = _jd(body["jd_id"])
    version = body["jd_version"]
    if version < 1 or version not in jd["versions"]:
        raise _MockError(409, "jd_not_locked")
    cv_ids = [key for key, row in STATE.cvs.items() if row["status"] == "indexed"]
    chosen = body.get("cv_ids")
    if chosen is not None:
        cv_ids = [key for key in cv_ids if key in chosen]
    if not cv_ids:
        raise _MockError(409, "no_indexed_cvs")
    number = STATE.next_id()
    methods = METHODS if body["method"] == "all" else (body["method"],)
    run_ids = {}
    for method in methods:
        run_id = f"run_mock_{number}_{method}"
        run_ids[method] = run_id
        ordered = data.ranking(method, cv_ids)[: body["N"]]
        STATE.runs[run_id] = {
            "run_id": run_id,
            "jd_id": body["jd_id"],
            "jd_version": version,
            "method": method,
            "N": body["N"],
            "k": body["k"],
            "models": {"embedding": "mo-hinh-mau"},
            "prompt_version": "rerank@1" if method == "hybrid_ce_llm" else None,
            "duration_s": 4.0,
            "filters": body.get("filters") or {},
            "selected_cvs": None if chosen is None else len(chosen),
            "tokens": {"in": 0, "out": 0},
            "stage_timings": {},
            "results": [
                data.match_result(run_id, cv_id, method, rank, body["jd_id"], version)
                for rank, cv_id in enumerate(ordered, start=1)
            ],
        }
    ref = run_ids[methods[0]]
    if body["method"] == "all":
        ref = f"run_mock_{number}_all"
        STATE.runs[ref] = {
            **{key: STATE.runs[run_ids[methods[0]]][key] for key in _RUN_KEYS},
            "run_id": ref,
            "method": "all",
            "runs": run_ids,
        }
    return _job("screening", ref)


def _run(run_id: str) -> dict[str, Any]:
    run = STATE.runs.get(run_id)
    if run is None:
        raise _MockError(404, "screening_not_found")
    return run


def _candidate(run_id: str, cv_id: str) -> dict[str, Any]:
    for row in _run(run_id).get("results", []):
        if row["cv_id"] == cv_id:
            return dict(row)
    raise _MockError(404, "candidate_not_found")


def _detail(run_id: str, cv_id: str) -> dict[str, Any]:
    """F6.1 — Như router thật: chỉ bằng chứng đã xác minh, kèm đoạn tô sáng."""
    row = _candidate(run_id, cv_id)
    run = _run(run_id)
    text = STATE.cvs.get(cv_id, {}).get("anon_text") or ""
    requirements, spans = [], []
    for item in row["requirements"]:
        evidence = []
        for found in item["evidence"]:
            if not found["verified"]:
                continue
            start = text.find(found["quote"])
            if start >= 0:
                end = start + len(found["quote"])
                found = {**found, "start": start, "end": end}
                spans.append({"start": start, "end": end, "req_id": item["req_id"]})
            evidence.append(found)
        requirements.append({**item, "evidence": evidence})
    version = _jd(run["jd_id"])["versions"][run["jd_version"]]
    unscored = row["method"] in ("tfidf", "dense")
    return {
        **row,
        "requirements": requirements,
        "excluded_requirements": [
            {
                "req_id": item["req_id"],
                "requirement": item["text"],
                "excluded_reason": item["excluded_reason"],
            }
            for item in version
            if item.get("excluded_reason")
        ],
        "highlights": spans,
        "note": "Phương pháp này không chấm từng yêu cầu" if unscored else None,
    }


def _summary(run_id: str, cv_id: str) -> dict[str, Any]:
    _candidate(run_id, cv_id)
    scored = _run(run_id)["method"] == "hybrid_ce_llm"
    text = "Tóm tắt mẫu: ứng viên có bằng chứng cho một phần yêu cầu của vị trí."
    for row in _run(run_id)["results"]:
        if scored and row["cv_id"] == cv_id:
            row["summary"] = text
    return {
        "run_id": run_id,
        "cv_id": cv_id,
        "summary": text if scored else None,
        "model": "mo-hinh-mau" if scored else None,
        "prompt_version": "summary@1" if scored else None,
    }


def _compare(run_id: str, cv_ids: list[str]) -> dict[str, Any]:
    if len(cv_ids) > 3:
        raise _MockError(422, "too_many_candidates")
    if len(set(cv_ids)) != len(cv_ids) or len(cv_ids) < 2:
        raise _MockError(422, "invalid_parameters")
    results = [_detail(run_id, cv_id) for cv_id in cv_ids]
    method = _run(run_id)["method"]
    scored = method not in ("tfidf", "dense")
    rows: dict[str, dict[str, Any]] = {}
    for result in results:
        for item in result["requirements"] if scored else []:
            rows.setdefault(item["req_id"], item)
    table = []
    for req_id, item in rows.items():
        cells = []
        for result in results:
            found = next(
                (r for r in result["requirements"] if r["req_id"] == req_id), None
            )
            quote = next((e["quote"] for e in (found or {}).get("evidence", [])), None)
            cells.append(
                {
                    "cv_id": result["cv_id"],
                    "score": (found or {}).get("score"),
                    "status": (found or {}).get("status"),
                    "quote": quote,
                }
            )
        table.append(
            {
                "req_id": req_id,
                "requirement": item["requirement"],
                "priority": item["priority"],
                "weight": item["weight"],
                "cells": cells,
            }
        )
    keys = (
        "cv_id",
        "rank",
        "final_score",
        "flags",
        "matched_skills",
        "missing_skills",
        "summary",
    )
    return {
        "run_id": run_id,
        "method": method,
        "candidates": [{key: result[key] for key in keys} for result in results],
        "rows": table,
        "note": None if scored else "Phương pháp này không chấm từng yêu cầu",
    }


def _export(run_id: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        [
            "rank",
            "cv_id",
            "final_score",
            "flags",
            "matched_skills",
            "missing_skills",
            "summary",
        ]
    )
    for row in _run(run_id).get("results", []):
        writer.writerow(
            [
                row["rank"],
                row["cv_id"],
                row["final_score"],
                ";".join(row["flags"]),
                ";".join(row["matched_skills"]),
                ";".join(row["missing_skills"]),
                row["summary"] or "",
            ]
        )
    return "\ufeff" + out.getvalue()


def _sample_answer(fintech: bool) -> dict[str, Any]:
    """F7.8 — Hai câu hỏi mẫu còn lại; câu fintech có một người “chỉ nhắc tới”."""
    rows = [
        (
            data.CV04,
            "Xây dựng pipeline Airflow bằng Python và SQL trên PostgreSQL.",
            "Built Airflow pipelines in Python and SQL on PostgreSQL",
            "mentioned" if fintech else "confirmed",
        )
    ]
    if fintech:
        rows.insert(
            0,
            (
                data.CV01,
                "Làm backend cho công ty thanh toán và tối ưu truy vấn PostgreSQL.",
                "Tối ưu truy vấn PostgreSQL",
                "confirmed",
            ),
        )
    rows = [row for row in rows if row[0] in STATE.cvs]
    fit = [row for row in rows if row[3] == "confirmed"]
    return {
        "status": "answered" if fit else "not_found",
        "answer": f"Có {len(fit)} người phù hợp."
        if fit
        else "Không tìm thấy ứng viên phù hợp trong dữ liệu.",
        "claims": [
            {
                "text": text,
                "quote": quote,
                "sources": [{"cv_id": cv_id, "chunk_id": f"{cv_id}#1"}],
            }
            for cv_id, text, quote, _ in fit
        ],
        "candidates": [row[0] for row in fit],
        "matches": [
            {
                "cv_id": cv_id,
                "evidence": [{"chunk_id": f"{cv_id}#1", "quote": quote}],
                "total_years": (data.extracted(cv_id) or {}).get("total_years"),
                "verdict": verdict,
            }
            for cv_id, _, quote, verdict in rows
        ],
        "scanned_cvs": len(STATE.cvs),
    }


def _answer(question: str) -> dict[str, Any]:
    base: dict[str, Any] = {
        "claims": [],
        "candidates": [],
        "refusal_reason": None,
        "prompt_version": "qa@3",
    }
    if _SENSITIVE.search(question):
        return {
            **base,
            "status": "refused",
            "answer": "Hệ thống không lọc hay so sánh ứng viên theo tuổi, giới "
            "tính, tôn giáo, quê quán, tình trạng hôn nhân hoặc các đặc điểm cá "
            "nhân khác.",
            "refusal_reason": "Câu hỏi nhắc đến đặc điểm cá nhân.",
        }
    if "cobol" in question.lower():
        return {
            **base,
            "status": "not_found",
            "answer": "Không tìm thấy ứng viên phù hợp trong dữ liệu.",
        }
    if "fintech" in question.lower() or "airflow" in question.lower():
        return {**base, **_sample_answer("fintech" in question.lower())}
    claims = [
        {
            "text": f"{data.CV01} dùng Python từ 07/2019 và dùng Docker trong vị trí "
            "hiện tại.",
            "quote": "Đóng gói và triển khai dịch vụ bằng Docker",
            "sources": [{"cv_id": data.CV01, "chunk_id": f"{data.CV01}#1"}],
        },
        {
            "text": f"{data.CV04} dùng Python và Docker cho các pipeline dữ liệu.",
            "quote": "Containerized jobs with Docker",
            "sources": [{"cv_id": data.CV04, "chunk_id": f"{data.CV04}#1"}],
        },
    ]
    claims = [c for c in claims if c["sources"][0]["cv_id"] in STATE.cvs]  # type: ignore[index]
    return {
        **base,
        "status": "answered",
        "answer": f"Có {len(claims)} người phù hợp.",
        "claims": claims,
        "candidates": [c["sources"][0]["cv_id"] for c in claims],  # type: ignore[index]
        "matches": [
            {
                "cv_id": c["sources"][0]["cv_id"],  # type: ignore[index]
                "evidence": [
                    {"chunk_id": c["sources"][0]["chunk_id"], "quote": c["quote"]}  # type: ignore[index]
                ],
                "total_years": None,
                "verdict": "confirmed",
            }
            for c in claims
        ],
        "scanned_cvs": len(STATE.cvs),
    }


def _person_answer(answer: dict[str, Any], cv_id: str) -> dict[str, Any]:
    """F7.10 — Chỉ giữ các ý có nguồn từ CV được hỏi."""
    body = {k: v for k, v in answer.items() if k not in {"matches", "scanned_cvs"}}
    body["prompt_version"] = "qa_person@1"
    if body["status"] == "refused":
        return body
    claims = [c for c in body["claims"] if c["sources"][0]["cv_id"] == cv_id]
    text = " ".join(claim["text"].replace(cv_id, "Người này") for claim in claims)
    return {
        **body,
        "status": "answered" if claims else "not_found",
        "answer": text if claims else "CV của người này không nhắc tới điều đó.",
        "claims": claims,
        "candidates": [cv_id] if claims else [],
    }


def _save_turn(
    body: dict[str, Any], answer: dict[str, Any], cv_id: str | None = None
) -> int | None:
    """F7.11 — Lưu lượt hỏi như API thật."""
    if not (key := body.get("session_id")):
        return None
    now = datetime.now(UTC).isoformat()
    head = {"session_id": key, "title": body["question"][:120], "created_at": now}
    chat = STATE.chats.setdefault(key, {**head, "turns": []})
    turn_id = STATE.next_id()
    chat["updated_at"] = now
    chat["turns"].append(
        {
            "turn_id": turn_id,
            "cv_id": cv_id,
            "question": body["question"],
            "status": "done",
            "answer": answer,
            "rating": None,
            "created_at": now,
        }
    )
    return turn_id


def _chat_route(method: str, parts: list[str], params: Any, json: Any) -> Any:
    """F7.11 — Danh sách, mở lại, đổi tên và xóa cuộc hỏi đáp."""
    if not parts:
        rows = sorted(STATE.chats.values(), key=lambda c: c["updated_at"], reverse=True)
        return 200, _page([{**c, "turns": len(c["turns"])} for c in rows], params)
    if parts[0] not in STATE.chats:
        raise _MockError(404, "qa_session_not_found")
    if method == "DELETE":
        del STATE.chats[parts[0]]
        return 204, None
    if method == "PUT" and len(parts) == 4:
        turn_id = int(parts[2])
        turns = STATE.chats[parts[0]]["turns"]
        for turn in turns:
            if turn["turn_id"] == turn_id:
                turn["rating"] = json["rating"]
        return 204, None
    if method == "PUT":
        STATE.chats[parts[0]]["title"] = json["title"]
        return 204, None
    return 200, copy.deepcopy(STATE.chats[parts[0]])


def _answer_lines(answer: dict[str, Any], turn_id: int | None = None) -> str:
    """F7.9 — Danh sách chưa kiểm tra trước, câu trả lời đầy đủ sau."""
    steps: list[dict[str, Any]] = []
    if matches := answer.get("matches"):
        unchecked = [{**match, "verdict": "unchecked"} for match in matches]
        text = f"Có {len(matches)} người có nhắc tới."
        listed = {**answer, "answer": text, "claims": [], "candidates": []}
        steps.append({"answer": {**listed, "matches": unchecked}})
    steps.append({"answer": answer})
    if turn_id is not None:
        steps[0]["turn_id"] = turn_id
    steps.append({"done": True})
    return "".join(json_lib.dumps(step) + "\n" for step in steps)


def _check_aliases(skill: dict[str, Any]) -> None:
    def names(row: dict[str, Any]) -> set[str]:
        extra = [n for values in row.get("lang_aliases", {}).values() for n in values]
        return {n.casefold() for n in [row["name"], *row.get("aliases", []), *extra]}

    for other in STATE.skills.values():
        if other["skill_id"] != skill["skill_id"] and names(other) & names(skill):
            raise _MockError(409, "alias_conflict")


def _skill_route(method: str, parts: list[str], params: Any, json: Any) -> Any:
    if len(parts) == 1:
        if method == "GET":
            rows = sorted(STATE.skills.values(), key=lambda row: row["skill_id"])
            if params.get("category"):
                rows = [r for r in rows if r["category"] == params["category"]]
            if params.get("q"):
                wanted = str(params["q"]).casefold()
                rows = [
                    r
                    for r in rows
                    if wanted in {n.casefold() for n in [r["name"], *r["aliases"]]}
                ]
            return _page(rows, params)
        if json["skill_id"] in STATE.skills:
            raise _MockError(409, "duplicate_skill_id")
        _check_aliases(json)
        STATE.skills[json["skill_id"]] = json
        return json
    if parts[1] == "suggestions":
        return _page(
            [
                {
                    "raw": "Svelte",
                    "count": 7,
                    "example_cv_ids": [data.CV02],
                    "suggested_parent": None,
                }
            ],
            params,
        )
    skill_id = parts[1]
    if skill_id not in STATE.skills:
        raise _MockError(404, "skill_not_found")
    if method == "DELETE":
        del STATE.skills[skill_id]
        return None
    skill = {**json, "skill_id": skill_id}
    _check_aliases(skill)
    STATE.skills[skill_id] = skill
    return skill


def _labeling(parts: list[str], params: Any, json: Any) -> Any:
    pairs = client._fixture_pairs()
    for pair in pairs:
        jd, cv = STATE.jds.get(pair["jd_id"]), STATE.cvs.get(pair["cv_id"])
        pair["jd_text"] = jd["text"] if jd else pair["jd_text"]
        pair["anon_text"] = (cv and cv["anon_text"]) or pair["anon_text"]
    if parts[1] == "pairs":
        if params.get("jd_id"):
            pairs = [p for p in pairs if p["jd_id"] == params["jd_id"]]
        if params.get("disagreement") is not None:
            wanted = str(params["disagreement"]).lower() == "true"
            pairs = [p for p in pairs if p["disagreement"] is wanted]
        return _page(pairs, params)
    if parts[1] == "disagreements":
        return [
            {
                "pair_id": p["pair_id"],
                "jd_id": p["jd_id"],
                "cv_id": p["cv_id"],
                **p["labels"],
            }
            for p in pairs
            if p["disagreement"]
        ]
    if parts[1] == "agreement":
        audit = {
            "phase": "agreement",
            "round": 1,
            "mode": "fake",
            "prompt_version": "label_judge@1",
            "n_pairs": 3,
            "kappa_a_b": 0.75,
            "kappa_a_d1": None,
            "kappa_b_d1": None,
            "passed": True,
            "status": "passed",
            "created_at": "2026-12-23T10:00:00+00:00",
        }
        return {
            "run_fingerprint": "du-lieu-mau",
            "calibration": [],
            "agreement": [audit],
            "ready_to_finalize": True,
        }
    if parts[1] == "labels":
        return json
    if parts[1] == "pools":
        return {
            "pool_version": json.get("pool_version", 1),
            "seed": json.get("seed", 13),
            "items": [],
            "total": 0,
        }
    raise _MockError(404, "not_found")


def _eval(parts: list[str], json: Any) -> Any:
    if parts[1] == "configs":
        found = report_files.load_configs()
        return {"items": [{"file": k, "config": v} for k, v in found.items()]}
    if parts[1] == "reports":
        if len(parts) == 2:
            return {"items": [report_files.SAMPLE_REPORT]}
        if parts[2] != report_files.SAMPLE_REPORT:
            raise _MockError(404, "report_not_found")
        tables = {
            name.removesuffix(".csv"): list(csv.DictReader(io.StringIO(text)))
            for name, text in data.reports().items()
        }
        return {
            "report": parts[2],
            "sample": True,
            "warning": report_files.CIRCULARITY_WARNING,
            "tables": tables,
        }
    if parts[1] == "bias":
        return _job("bias", "bias_mock")
    if len(parts) == 2:
        if json.get("split") == "test" and not json.get("final"):
            raise _MockError(422, "test_confirmation_required")
        return _job("evaluation", f"run_mock_eval_{STATE.next_id()}")
    if parts[3] == "metrics":
        return {"run_id": parts[2], "P@5": 0.4, "nDCG@10": 0.51, "MRR": 0.55}
    if parts[3] == "errors":
        return {
            "items": [{"cv_id": data.CV04, "label": 3, "rank": 12, "cause": "synonym"}]
        }
    raise _MockError(404, "not_found")


def _route(
    method: str,
    parts: list[str],
    params: Mapping[str, Any],
    json: Any,
    form: Mapping[str, str] | None,
    files: Any,
    headers: Mapping[str, str],
) -> tuple[int, Any]:
    head = parts[0]
    if head == "health":
        return 200, {
            name: "ok"
            for name in (
                "api",
                "db",
                "vector_db",
                "llm",
                "embedding",
                "reranker",
                "ingestion",
            )
        }
    if head == "config":
        return 200, {
            "llm_mode": "local",
            "llm_model": "mo-hinh-mau",
            "embed_model": "BAAI/bge-m3",
            "rerank_model": "BAAI/bge-reranker-v2-m3",
            "ocr_engine": "none",
            "top_n": 20,
            "top_k": 10,
            "must_have_penalty": 0.7,
            "llm_api_key": "****",
            "judge_api_key": None,
        }
    if head == "prompts":
        return 200, {"active": {"extract_cv": 3, "jd_analysis": 3, "rerank": 1}}
    if head == "jobs":
        return 200, _get_job(parts[1])
    if head == "cvs":
        if len(parts) == 1:
            if method == "POST":
                return 202, _upload(files)
            rows = [
                {k: v for k, v in row.items() if k not in {"anon_text", "sections"}}
                for row in STATE.cvs.values()
                if params.get("status") in (None, row["status"])
            ]
            return 200, _page(rows, params)
        if method == "POST" and parts[1] == "ocr":
            raise _MockError(409, "ocr_disabled")
        row = _cv(parts[1])
        if method == "DELETE":
            del STATE.cvs[parts[1]]
            counts = (
                "files",
                "chunks",
                "vectors",
                "bm25_docs",
                "results",
                "labels",
                "pii_rows",
            )
            return 200, {"cv_id": parts[1], **dict.fromkeys(counts, 1)}
        if len(parts) == 3 and parts[2] == "contact":
            if headers.get("X-Confirm") != "yes":
                raise _MockError(400, "confirmation_required")
            return 200, {
                "cv_id": parts[1],
                "contact": {
                    "name": ["Ứng viên mẫu"],
                    "email": ["ung.vien.mau@example.com"],
                    "phone": ["0900 000 000"],
                },
            }
        if len(parts) == 3 and parts[2] == "extracted":
            found = data.extracted(parts[1])
            if found is None:
                raise _MockError(404, "extraction_not_found")
            return 200, {"data": found, "meta": {"prompt_version": "extract_cv@3"}}
        return 200, row
    if head == "jds":
        if len(parts) == 1:
            if method == "POST":
                return 201, _create_jd(json, form, files)
            return 200, _page([_jd_record(k) for k in STATE.jds], params)
        jd = _jd(parts[1])
        if len(parts) == 2:
            versions = sorted({0, *jd["versions"]}, reverse=True)
            return 200, {
                **_jd_record(parts[1]),
                "versions": [
                    {
                        "version": v,
                        "locked_at": "2026-12-23T10:00:00+00:00" if v else None,
                    }
                    for v in versions
                ],
            }
        if parts[2] == "analyze":
            jd["versions"][0] = data.requirements()
            return 200, {
                "data": _jd_payload(parts[1], 0),
                "meta": {
                    "prompt_version": "jd_analysis@3",
                    "model": "mo-hinh-mau",
                    "created_at": "2026-12-23T10:00:00+00:00",
                },
            }
        if parts[2] == "requirements":
            jd["versions"][0] = copy.deepcopy(json["requirements"])
            return 200, {
                "jd_id": parts[1],
                "version": 0,
                "title": jd["title"],
                "requirements": jd["versions"][0],
            }
        if parts[2] == "lock":
            if not jd["versions"].get(0):
                raise _MockError(422, "no_requirements")
            version = max(jd["versions"]) + 1
            jd["versions"][version] = copy.deepcopy(jd["versions"][0])
            return 200, {
                "jd_id": parts[1],
                "version": version,
                "title": jd["title"],
                "text": jd["text"],
                "locked_at": "2026-12-23T10:00:00+00:00",
            }
        return 200, _jd_payload(parts[1], int(parts[3]))
    if head == "screenings":
        if len(parts) == 1:
            return (200, _runs(params)) if method == "GET" else (202, _screen(json))
        run = _run(parts[1])
        if len(parts) == 2:
            result = dict(run)
            if "results" in result and params.get("limit"):
                result["results"] = result["results"][: int(params["limit"])]
            return 200, result
        if parts[2] == "candidates":
            if len(parts) == 5 and parts[4] == "summary":
                return 200, _summary(parts[1], parts[3])
            return 200, _detail(parts[1], parts[3])
        if parts[2] == "compare":
            return 200, _compare(parts[1], str(params.get("cv_ids", "")).split(","))
        if parts[2] == "feedback":
            STATE.feedback[(parts[1], json["cv_id"])] = dict(json)
            return 200, dict(json)
        if parts[2] == "export":
            return 200, _export(parts[1])
    if head == "qa":
        if len(parts) > 1 and parts[1] == "sessions":
            return _chat_route(method, parts[2:], params, json)
        answer = _answer(json["question"])
        if len(parts) == 3:
            answer = _person_answer(answer, _cv(parts[2])["cv_id"])
            _save_turn(json, answer, parts[2])
            return 200, answer
        turn_id = _save_turn(json, answer)
        return 200, _answer_lines(answer, turn_id) if len(parts) > 1 else answer
    if head == "skills":
        return 200, _skill_route(method, parts, params, json)
    if head == "labeling":
        return 200, _labeling(parts, params, json)
    if head == "eval":
        result = _eval(parts, json)
        return (202 if method == "POST" else 200), result
    raise _MockError(404, "not_found")


def handle(
    method: str,
    path: str,
    *,
    params: Mapping[str, Any] | None = None,
    json: Any = None,
    data: Mapping[str, str] | None = None,
    files: Any = None,
    headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    """T60 — Xử lý một yêu cầu giả và trả `httpx.Response` như API thật."""
    parts = [unquote(part) for part in path.strip("/").split("/")]
    try:
        status, body = _route(
            method, parts, params or {}, json, data, files, headers or {}
        )
    except _MockError as error:
        return httpx.Response(error.status, json={"error": {"code": error.code}})
    except (KeyError, IndexError, ValueError, TypeError):
        return httpx.Response(422, json={"error": {"code": "validation_error"}})
    if body is None:
        return httpx.Response(status)
    if isinstance(body, str):
        return httpx.Response(status, content=body.encode("utf-8"))
    return httpx.Response(status, json=body)
