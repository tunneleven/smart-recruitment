"""F5.1 — Baseline TF-IDF trên toàn văn CV ẩn danh và JD."""

from collections.abc import Mapping
from importlib.metadata import version

from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]
from sklearn.metrics.pairwise import cosine_similarity  # type: ignore[import-untyped]

from core.ingestion.tokenize import tokenize
from core.schemas import MatchResult


def rank_tfidf(
    jd_text: str,
    candidates: Mapping[str, str],
    *,
    run_id: str,
    jd_id: str | None = None,
    jd_version: int | None = None,
) -> list[MatchResult]:
    """F5.1 — Fit chỉ trên JD và CV của lượt hiện tại, hòa điểm theo cv_id."""
    ids = sorted(candidates)
    if not ids:
        return []
    documents = [jd_text, *(candidates[cv] for cv in ids)]
    model = TfidfVectorizer(
        tokenizer=tokenize,
        token_pattern=None,
        lowercase=False,
        ngram_range=(1, 2),
        min_df=1,
        sublinear_tf=True,
    )
    try:
        corpus = model.fit_transform(documents)
    except ValueError as error:
        if "empty vocabulary" not in str(error):
            raise
        values = [0.0] * len(ids)
    else:
        values = [
            float(score) for score in cosine_similarity(corpus[:1], corpus[1:])[0]
        ]
    scores = sorted(zip(ids, values, strict=True), key=lambda row: (-row[1], row[0]))
    provenance = {"tfidf": f"scikit-learn@{version('scikit-learn')}"}
    jd_fields = {
        k: v
        for k, v in {"jd_id": jd_id, "jd_version": jd_version}.items()
        if v is not None
    }
    return [
        MatchResult.model_validate(
            {
                "run_id": run_id,
                "cv_id": cv_id,
                "method": "tfidf",
                "rank": rank,
                "final_score": min(1.0, max(0.0, score)),
                "stage_scores": {"tfidf": score},
                "requirements": [],
                "flags": [],
                "models": provenance,
                **jd_fields,
            }
        )
        for rank, (cv_id, score) in enumerate(scores, 1)
    ]
