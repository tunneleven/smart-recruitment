import pytest

from eval.metrics import evaluate_rankings


def test_f9_2_ac1_hand_calculated_ranking() -> None:
    report = evaluate_rankings(
        {"jd": {"a": 3, "b": 0, "c": 2, "d": 1, "e": 0}},
        {"jd": ["a", "b", "c", "d", "e"]},
        dataset="team_vi",
        ndcg_k=5,
    )

    assert report.precision_at == {5: 0.4, 10: 0.2}
    assert report.mrr == 1.0
    assert report.ndcg is not None
    assert round(report.ndcg, 4) == 0.9305
    assert report.r_precision == 0.5
    assert report.short_jd_counts == {5: 0, 10: 1}
    assert report.recall is None


def test_f9_2_ac2_matches_ranx() -> None:
    from ranx import evaluate

    qrels = {
        "jd1": {"a": 3, "b": 2, "c": 1, "d": 0},
        "jd2": {"a": 0, "b": 1, "c": 2, "d": 3},
    }
    rankings = {"jd1": ["unseen", "b", "c", "a"], "jd2": ["b", "d"]}
    pre_rerank = {"jd1": ["unseen", "a", "b"], "jd2": ["d", "c", "unseen"]}
    report = evaluate_rankings(
        qrels, rankings, dataset="team_vi", pre_rerank=pre_rerank, recall_n=2
    )

    run = {
        jd_id: {cv_id: -rank for rank, cv_id in enumerate(ranking)}
        for jd_id, ranking in rankings.items()
    }
    expected = evaluate(
        qrels,
        run,
        ["precision@5-l2", "precision@10-l2", "ndcg@10", "mrr-l2", "r-precision-l2"],
    )
    assert isinstance(expected, dict)
    actual = {
        "precision@5-l2": report.precision_at[5],
        "precision@10-l2": report.precision_at[10],
        "ndcg@10": report.ndcg,
        "mrr-l2": report.mrr,
        "r-precision-l2": report.r_precision,
    }
    for metric, score in actual.items():
        assert score is not None
        assert abs(score - expected[metric]) < 1e-6

    pre_run = {
        jd_id: {cv_id: -rank for rank, cv_id in enumerate(ranking)}
        for jd_id, ranking in pre_rerank.items()
    }
    expected_recall = evaluate(qrels, pre_run, "recall@2-l2")
    assert isinstance(expected_recall, float)
    assert report.recall is not None
    assert abs(report.recall - expected_recall) < 1e-6


def test_f9_2_d1_keeps_separate_macro_cohorts() -> None:
    report = evaluate_rankings(
        {
            "enough": {"a": 2, "b": 0, "c": 0},
            "enough_no_hits": {"a": 2, "b": 0, "c": 0, "d": 0},
            "too_few": {"a": 2},
            "potential_only": {"a": 1, "b": 0, "c": 0},
            "no_gain": {"a": 0, "b": 0, "c": 0},
        },
        {
            "enough": ["a", "b", "c"],
            "too_few": ["a"],
            "potential_only": ["a", "b", "c"],
            "no_gain": ["a", "b", "c"],
        },
        dataset="resume_jd_fit_en",
    )

    assert report.precision_at == {5: 0.1, 10: 0.05}
    assert report.mrr == report.r_precision == 0.5
    assert report.ndcg == 0.75
    assert report.skipped_binary_jds == 3
    assert report.skipped_ndcg_jds == 1
    assert report.short_jd_counts == {5: 2, 10: 2}
    assert report.per_jd["too_few"].mrr is None
    assert report.per_jd["too_few"].ndcg == 1.0
    assert report.per_jd["enough_no_hits"].mrr == 0.0
    assert report.per_jd["no_gain"].ndcg is None


def test_f9_2_other_datasets_keep_zero_gain_jds() -> None:
    report = evaluate_rankings(
        {"positive": {"a": 2}, "no_gain": {"a": 0}},
        {"positive": ["unseen", "a"], "no_gain": ["a"]},
        dataset="team_vi",
        pre_rerank={"positive": ["a"], "no_gain": ["a"]},
        recall_n=1,
    )

    assert report.precision_at == {5: 0.1, 10: 0.05}
    assert report.mrr == 0.25
    assert report.r_precision == 0.0
    assert report.recall == 0.5
    assert report.per_jd["no_gain"].ndcg == 0.0
    assert report.skipped_binary_jds == report.skipped_ndcg_jds == 0


def test_f9_2_empty_d1_cohort_is_not_a_measured_zero() -> None:
    report = evaluate_rankings(
        {"jd": {"a": 1}}, {"jd": ["a"]}, dataset="resume_jd_fit_en"
    )

    assert report.precision_at == {5: None, 10: None}
    assert report.mrr is None
    assert report.r_precision is None
    assert report.ndcg == 1.0


def test_f9_2_rejects_missing_recall_cutoff() -> None:
    with pytest.raises(ValueError, match="recall_n"):
        evaluate_rankings({}, {}, dataset="team_vi", pre_rerank={})
