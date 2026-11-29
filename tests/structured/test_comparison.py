from desk.structured.comparison import summarize_model_run


def test_summary_unknown_cost_is_not_zero():
    rows = [
        {"status": "valid", "input_tokens": 10, "output_tokens": 20, "estimated_cost": None},
        {"status": "needs_review", "input_tokens": 2, "output_tokens": 4, "estimated_cost": 0},
    ]
    summary = summarize_model_run(rows)
    assert summary["valid_percent"] == 50
    assert summary["repaired_percent"] == 0
    assert summary["average_tokens"] == 18
    assert summary["cost_per_email"] is None
    assert summary["accuracy"] is None
