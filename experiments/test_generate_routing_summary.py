from experiments import generate_routing_summary as summary_module


def make_record(task_id, method, status="success", **overrides):
    record = {
        "task_id": task_id,
        "method": method,
        "status": status,
        "selected_model": "low",
        "latency_ms": 0.0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "error": None,
    }
    record.update(overrides)
    return record


TASKS = [{"id": "T01"}, {"id": "T02"}]
INCOMPLETE_RECORDS = [
    make_record("T01", "fixed", latency_ms=100.0, total_tokens=10, cost_usd=0.1),
    make_record("T01", "rule_based", latency_ms=200.0, total_tokens=20, cost_usd=0.2),
    make_record("T01", "query_only", status="failed", error="provider down"),
    make_record("T02", "fixed", latency_ms=300.0, total_tokens=30, cost_usd=0.3),
    make_record("T02", "rule_based", latency_ms=400.0, total_tokens=40, cost_usd=0.4),
]


def test_summary_marks_incomplete_run_with_row_counts():
    text = summary_module.build_summary(
        INCOMPLETE_RECORDS,
        tasks=TASKS,
        source_name="experiments/fake.jsonl",
    )

    assert "Status: **INCOMPLETE RUN**" in text
    assert "- Source rows: **5** (4 success, 1 failed)" in text
    assert "- Expected rows for a complete run: **6** (2 tasks x 3 methods)" in text
    assert "`query_only`: 1/2 unique task rows present; missing 1: T02" in text
    assert "provider down" in text


def test_summary_has_per_method_table_and_known_limitation():
    text = summary_module.build_summary(INCOMPLETE_RECORDS, tasks=TASKS)

    assert (
        "| Method | Rows | Unique tasks | Success rate | Avg latency (ms) "
        "| Avg tokens | Cost (USD) | Failures |"
    ) in text
    assert "| fixed | 2 | 2 | 2/2 (100.0%) | 200.00 | 20.00 | 0.4000 | 0 |" in text
    assert "| query_only | 1 | 1 | 0/1 (0.0%) | 0.00 | 0.00 | 0.0000 | 1 |" in text
    assert "difficulty" in text.lower()
    assert "intentionally unchanged" in text


def test_complete_run_is_not_marked_incomplete():
    records = [
        make_record(task_id, method, latency_ms=10.0, total_tokens=5)
        for task_id in ("T01", "T02")
        for method in summary_module.VALID_METHODS
    ]

    text = summary_module.build_summary(records, tasks=TASKS)

    assert "Status: **COMPLETE**" in text
    assert "INCOMPLETE RUN" not in text


def test_write_summary_creates_markdown_file(tmp_path):
    output_path = tmp_path / "routing_comparison_summary.md"

    result = summary_module.write_summary(
        INCOMPLETE_RECORDS,
        output_path=output_path,
        tasks=TASKS,
        source_name="experiments/fake.jsonl",
    )

    assert result == output_path
    assert output_path.read_text(encoding="utf-8").startswith(
        "# Routing comparison summary"
    )
