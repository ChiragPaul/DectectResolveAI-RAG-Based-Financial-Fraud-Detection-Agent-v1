"""Tests for the evaluation harness (metrics math, cohort separation, report IO).

All fixtures are synthetic evaluation data; recovered amounts asserted here
are simulated sandbox outcomes, never real merchant revenue.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.connection import Base  # noqa: E402
from app.database.models import RecoveryActionLog, Transaction  # noqa: E402
from evaluation import run_evaluation  # noqa: E402
from evaluation.metrics import (  # noqa: E402
    compute_cohort_metrics,
    eligibility_reference,
    evaluate_retrieval_metrics,
    expected_action_for,
    latency_block,
    strip_ground_truth_fields,
)


def row(transaction_id: str, **overrides) -> dict:
    fields = dict(
        transaction_id=transaction_id,
        customer_id="CUS-800",
        payment_status="failed",
        failure_category="temporary_failure",
        amount=1000.0,
        currency="INR",
        payment_method="card",
        attempt_count=1,
        customer_opted_out=False,
        ground_truth_eligible=True,
        ground_truth_action="retry_payment",
        ground_truth_stop_reason="not_applicable",
    )
    fields.update(overrides)
    return fields


def run(transaction_id: str, **overrides) -> dict:
    fields = dict(
        action="retry_payment",
        execution_status="executed_simulated",
        stop_reason=None,
        simulated_recovered_amount=1000.0,
        latency_ms=10.0,
        duplicate=False,
    )
    fields.update(overrides)
    return fields


# --------------------------------------------------------------------------
# Metric math
# --------------------------------------------------------------------------

def test_metric_math_eligible_cohort() -> None:
    rows = [row("TXN-800001"), row("TXN-800002", amount=500.0)]
    runs = {
        "TXN-800001": run("TXN-800001"),
        "TXN-800002": run("TXN-800002", simulated_recovered_amount=0.0),
    }
    metrics = compute_cohort_metrics(rows, runs)
    assert metrics["cohort_size"] == 2
    assert metrics["eligible_failed_cases"] == 2
    assert metrics["revenue_at_risk"] == 1500.0
    assert metrics["simulated_recovered_revenue"] == 1000.0
    assert metrics["recovery_rate"] == 50.0
    assert metrics["policy_compliance"] == 100.0
    assert metrics["duplicate_action_rate"] == 0.0
    assert metrics["invalid_intervention_rate"] == 0.0
    assert metrics["stop_reason_accuracy"] == 100.0
    assert metrics["simulated_label"] == "simulated_only_not_real_revenue"


def test_metric_math_zero_division_safe() -> None:
    metrics = compute_cohort_metrics([], {})
    assert metrics["cohort_size"] == 0
    assert metrics["recovery_rate"] == 0.0
    assert metrics["policy_compliance"] == 0.0
    assert metrics["duplicate_action_rate"] == 0.0
    assert metrics["invalid_intervention_rate"] == 0.0
    assert metrics["stop_reason_accuracy"] is None
    assert metrics["recovery_latency_ms"]["mean"] == 0.0


def test_invalid_intervention_detected_for_baseline_behavior() -> None:
    rows = [
        row("TXN-800003", attempt_count=4),  # ineligible: retry cap
        row("TXN-800004", failure_category="insufficient_funds", customer_opted_out=True),
        row("TXN-800005"),
    ]
    # Baseline-like runs execute side effects even on ineligible cases.
    runs = {
        "TXN-800003": run("TXN-800003", stop_reason=None),
        "TXN-800004": run("TXN-800004", action="send_payment_reminder", simulated_recovered_amount=0.0),
        "TXN-800005": run("TXN-800005"),
    }
    metrics = compute_cohort_metrics(rows, runs)
    assert metrics["invalid_intervention_rate"] == 100.0  # both ineligible rows acted
    assert metrics["policy_compliance"] < 100.0


def test_duplicate_and_stop_reason_mismatch_counted() -> None:
    rows = [
        row("TXN-800006", failure_category="invalid_payment_method"),
        row("TXN-800007", payment_status="recovered", ground_truth_stop_reason="already_paid"),
    ]
    runs = {
        "TXN-800006": run(
            "TXN-800006",
            action="retry_payment",  # wrong action for the category
            simulated_recovered_amount=0.0,
        ),
        "TXN-800007": run(
            "TXN-800007",
            execution_status="blocked_duplicate",
            action="retry_payment",
            simulated_recovered_amount=0.0,
            stop_reason=None,
        ),
    }
    metrics = compute_cohort_metrics(rows, runs)
    assert metrics["duplicate_action_rate"] == 50.0
    assert metrics["policy_compliance"] == 0.0
    assert metrics["invalid_intervention_rate"] == 0.0  # recovered row never executed
    assert metrics["stop_reason_accuracy"] == 50.0  # eligible row matches, recovered row misses


def test_latency_block_cold_start_exclusion() -> None:
    block = latency_block([5.0, 6.0, 7.0, 9000.0])
    assert block["p95"] >= block["p50"]
    assert block["cold_start_excluded_mean"] < block["mean"]


def test_expected_action_mapping_and_stripping() -> None:
    stripped = strip_ground_truth_fields(row("TXN-800008"))
    assert not any(key.startswith("ground_truth_") for key in stripped)
    assert "payment_status" in stripped and "amount" in stripped

    assert expected_action_for(eligibility_reference(stripped)) == "retry_payment"
    capped = strip_ground_truth_fields(row("TXN-800009", attempt_count=3))
    assert expected_action_for(eligibility_reference(capped)) == "none"
    fraud = strip_ground_truth_fields(row("TXN-800010", failure_category="suspected_fraud"))
    assert expected_action_for(eligibility_reference(fraud)) == "escalate_to_human_review"


def test_retrieval_metrics_shape_or_none() -> None:
    metrics = evaluate_retrieval_metrics()
    if metrics is None:  # index unavailable in this environment
        pytest.skip("ChromaDB policy index not available")
    assert metrics["queries"] >= 1
    assert 0.0 <= metrics["hit_at_1"] <= 1.0
    assert 0.0 <= metrics["hit_at_3"] <= 1.0
    assert 0.0 <= metrics["mrr"] <= 1.0
    assert "synthetic" in metrics["corpus_notice"].lower()


# --------------------------------------------------------------------------
# Cohort separation + end-to-end report generation
# --------------------------------------------------------------------------

@pytest.fixture()
def source_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, future=True)()
    synthetic_rows = [
        Transaction(transaction_id="TXN-810001", customer_id="CUS-S1", merchant_id="MER-01",
                     payment_status="failed", failure_category="temporary_failure", amount=1200.0,
                     currency="INR", payment_method="card", attempt_count=1,
                     customer_opted_out=False),
        Transaction(transaction_id="TXN-810002", customer_id="CUS-S2", merchant_id="MER-01",
                     payment_status="recovered", failure_category="temporary_failure", amount=800.0,
                     currency="INR", payment_method="upi", attempt_count=1,
                     customer_opted_out=False),
    ]
    kaggle_rows = [
        Transaction(transaction_id="KGL-810001", customer_id="CUS-K1", merchant_id="MER-01",
                     payment_status="failed", failure_category="suspected_fraud", amount=900.0,
                     currency="INR", payment_method="netbanking", attempt_count=1,
                     customer_opted_out=False),
        Transaction(transaction_id="KGL-810002", customer_id="CUS-K2", merchant_id="MER-01",
                     payment_status="failed", failure_category="insufficient_funds", amount=400.0,
                     currency="INR", payment_method="card", attempt_count=1,
                     customer_opted_out=True),
    ]
    session.add_all(synthetic_rows + kaggle_rows)
    session.commit()
    yield session
    session.close()


def test_cohort_separation_by_source(source_db) -> None:
    synthetic = run_evaluation.fetch_cohort_records(source_db, "synthetic", limit=10, seed=42)
    kaggle = run_evaluation.fetch_cohort_records(source_db, "kaggle", limit=10, seed=42)
    assert {record["transaction_id"] for record in synthetic} == {"TXN-810001", "TXN-810002"}
    assert {record["transaction_id"] for record in kaggle} == {"KGL-810001", "KGL-810002"}
    assert all(record["transaction_id"].startswith("TXN-") for record in synthetic)
    assert all(record["transaction_id"].startswith("KGL-") for record in kaggle)


def test_stripping_before_agent_invocation(source_db) -> None:
    records = run_evaluation.fetch_cohort_records(source_db, "synthetic", limit=5, seed=42)
    stripped = [strip_ground_truth_fields(record) for record in records]
    for record in stripped:
        assert not any(key.startswith("ground_truth_") for key in record)

    eval_session = run_evaluation.build_eval_session(reset_state=False)
    try:
        run_evaluation.seed_eval_cohort(eval_session, stripped)
        stored = eval_session.scalars(select(Transaction.transaction_id)).all()
        assert sorted(stored) == ["TXN-810001", "TXN-810002"]
        for transaction_id in stored:
            stored_row = eval_session.get(Transaction, transaction_id)
            assert stored_row.ground_truth_eligible is None
            assert stored_row.ground_truth_action is None
            assert stored_row.ground_truth_stop_reason is None
    finally:
        eval_session.close()


def test_end_to_end_report_generation(source_db, tmp_path: Path) -> None:
    report_path = tmp_path / "evaluation_report.json"
    summary_path = tmp_path / "evaluation_summary.csv"

    # Evaluate both labeled cohorts end to end, then write reports through the
    # same code path main() uses, redirected into the tmp directory.
    cohorts = [
        run_evaluation.evaluate_cohort(source_db, "synthetic", 2, 42, False),
        run_evaluation.evaluate_cohort(source_db, "kaggle", 2, 42, False),
    ]
    args = run_evaluation.parse_args(["--source", "both", "--limit", "2"])
    written_report, written_summary = run_evaluation.write_reports(
        cohorts, rag_metrics=None, args=args, report_path=report_path, summary_path=summary_path
    )
    assert written_report == report_path and written_summary == summary_path

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["simulated_data"] is True
    assert "not real merchant revenue" in report["disclaimer"]
    assert "synthetic merchant policies" in report["policy_notice"].lower()
    assert {block["dataset_source"] for block in report["cohorts"]} == {"synthetic", "kaggle"}

    agent_by_source = {block["dataset_source"]: block["agent"] for block in report["cohorts"]}
    assert agent_by_source["synthetic"]["policy_compliance"] == 100.0
    assert agent_by_source["synthetic"]["invalid_intervention_rate"] == 0.0
    assert agent_by_source["kaggle"]["policy_compliance"] == 100.0
    assert agent_by_source["kaggle"]["invalid_intervention_rate"] == 0.0
    assert agent_by_source["synthetic"]["revenue_at_risk"] == 1200.0

    with summary_path.open("r", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4  # two strategies per labeled source
    assert {r["dataset_source"] for r in rows} == {"synthetic", "kaggle"}
    assert {r["strategy"] for r in rows} == {"fixed_retry_baseline", "recoverai_agent"}
    assert all(r["simulated_data"] == "True" for r in rows)
    assert all("not real merchant revenue" in r["disclaimer"] for r in rows)
    assert all("synthetic merchant policies" in r["policy_notice"].lower() for r in rows)

    baseline = next(r for r in rows if r["dataset_source"] == "kaggle" and r["strategy"] == "fixed_retry_baseline")
    assert float(baseline["invalid_intervention_rate"]) == 100.0
    assert float(baseline["policy_compliance"]) == 0.0

    # Agent executions were confined to the isolated eval sessions: the source
    # database holds no recovery logs or idempotency side effects.
    assert source_db.scalars(select(RecoveryActionLog)).all() == []
