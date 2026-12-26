"""CLI evaluation harness comparing the RecoverAI agent to fixed-retry baseline.

Cohorts stay strictly separated by dataset_source (synthetic TXN-* vs
kaggle-derived KGL-*); ground-truth labels are stripped before any strategy
runs; agent execution happens against an isolated evaluation database so
repeated runs never inflate duplicate_action_rate.

Every emitted number is a simulated evaluation outcome over synthetic data;
nothing here is real merchant revenue, and policy grounding uses synthetic
merchant policies (not official Razorpay policy).
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.connection import Base, SessionLocal
from app.database.models import Transaction
from app.services import recovery_service, transaction_service
from evaluation.metrics import (
    SIMULATED_DISCLAIMER,
    SYNTHETIC_POLICY_NOTICE,
    compute_cohort_metrics,
    evaluate_retrieval_metrics,
    strip_ground_truth_fields,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
EVAL_DIR = BACKEND_DIR / "evaluation"
REPORT_PATH = EVAL_DIR / "evaluation_report.json"
SUMMARY_CSV_PATH = EVAL_DIR / "evaluation_summary.csv"
EVAL_STATE_DB = BACKEND_DIR / "data" / "eval_state.db"

SOURCE_PREFIXES = {
    "synthetic": "TXN-",
    "kaggle": "KGL-",
}

SUMMARY_COLUMNS = [
    "dataset_source",
    "strategy",
    "cohort_size",
    "eligible_failed_cases",
    "revenue_at_risk",
    "simulated_recovered_revenue",
    "recovery_rate",
    "policy_compliance",
    "duplicate_action_rate",
    "invalid_intervention_rate",
    "latency_mean_ms",
    "latency_p50_ms",
    "latency_p95_ms",
    "latency_cold_start_excluded_mean_ms",
    "stop_reason_accuracy",
    "simulated_data",
    "disclaimer",
    "policy_notice",
]


def fetch_cohort_records(
    source_session,
    source: str,
    limit: int,
    seed: int,
) -> list[dict[str, Any]]:
    """Sample a reproducible cohort for one dataset source.

    Returns full row dicts including ground_truth_* labels; those labels are
    stripped later, before any strategy invocation.
    """
    prefix = SOURCE_PREFIXES[source]
    ids = list(
        source_session.scalars(
            select(Transaction.transaction_id)
            .where(Transaction.transaction_id.like(f"{prefix}%"))
            .order_by(Transaction.transaction_id)
        )
    )
    if not ids:
        return []
    sampled = random.Random(seed).sample(ids, min(limit, len(ids)))
    records: list[dict[str, Any]] = []
    for transaction_id in sampled:
        row = transaction_service.get_transaction(source_session, transaction_id)
        if row is None:
            continue
        occurred_at = row.occurred_at
        records.append(
            {
                "transaction_id": row.transaction_id,
                "customer_id": row.customer_id,
                "payment_status": row.payment_status,
                "failure_category": row.failure_category,
                "amount": float(row.amount or 0),
                "currency": row.currency,
                "payment_method": row.payment_method,
                "attempt_count": int(row.attempt_count or 0),
                "customer_opted_out": bool(row.customer_opted_out),
                "occurred_at": occurred_at.isoformat() if occurred_at else None,
                "ground_truth_eligible": row.ground_truth_eligible,
                "ground_truth_action": row.ground_truth_action,
                "ground_truth_stop_reason": row.ground_truth_stop_reason,
            }
        )
    return records


def build_eval_session(reset_state: bool):
    """Create an isolated evaluation database session.

    Default: a fresh in-memory SQLite namespace per run. With
    --reset-eval-state, the persistent eval_state.db file is deleted first and
    then used, proving clean-schema behavior for repeated CLI runs.
    """
    if reset_state:
        if EVAL_STATE_DB.exists():
            EVAL_STATE_DB.unlink()
        engine = create_engine(
            f"sqlite:///{EVAL_STATE_DB}",
            connect_args={"check_same_thread": False},
            future=True,
        )
    else:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, future=True)()


def seed_eval_cohort(eval_session, stripped_records: list[dict[str, Any]]) -> None:
    """Insert ground-truth-free transactions into the isolated eval database."""
    for record in stripped_records:
        cleaned = strip_ground_truth_fields(record)
        cleaned.pop("occurred_at", None)
        eval_session.add(
            Transaction(
                customer_id=cleaned.get("customer_id") or "CUS-EVAL",
                merchant_id="MER-01",
                transaction_id=cleaned["transaction_id"],
                payment_status=cleaned["payment_status"],
                failure_category=cleaned["failure_category"],
                amount=cleaned["amount"],
                currency=cleaned["currency"],
                payment_method=cleaned["payment_method"],
                attempt_count=cleaned["attempt_count"],
                customer_opted_out=cleaned["customer_opted_out"],
            )
        )
    eval_session.commit()


def run_baseline_strategy(
    stripped_records: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Naive fixed-retry baseline: retry every failed payment exactly once.

    Deliberately ignores opt-outs, retry caps, fraud escalation, and
    idempotency guards; those violations surface in policy_compliance and
    invalid_intervention_rate. Outcomes are simulated.
    """
    runs: dict[str, dict[str, Any]] = {}
    for record in stripped_records:
        transaction_id = record["transaction_id"]
        if record.get("payment_status") != "failed":
            runs[transaction_id] = {
                "action": "none",
                "execution_status": "skipped_not_failed",
                "stop_reason": None,
                "simulated_recovered_amount": 0.0,
                "latency_ms": 1.0,
                "duplicate": False,
            }
            continue
        retry_succeeds = (
            record.get("failure_category") in {"temporary_failure", "repeated_failure"}
            and int(record.get("attempt_count") or 0) < 3
        )
        runs[transaction_id] = {
            "action": "retry_payment",
            "execution_status": "executed_simulated",
            "stop_reason": None,
            "simulated_recovered_amount": float(record.get("amount") or 0) if retry_succeeds else 0.0,
            "latency_ms": 1.0,
            "duplicate": False,
        }
    return runs


def run_agent_strategy(
    eval_session,
    stripped_records: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Run the RecoverAI LangGraph agent via the service layer."""
    runs: dict[str, dict[str, Any]] = {}
    for record in stripped_records:
        transaction_id = record["transaction_id"]
        try:
            result = recovery_service.run_recovery(eval_session, transaction_id)
            runs[transaction_id] = {
                "action": result.get("recommended_action"),
                "execution_status": result.get("execution_status"),
                "stop_reason": result.get("stop_reason"),
                "simulated_recovered_amount": float(result.get("simulated_recovered_amount") or 0),
                "latency_ms": float(result.get("latency_ms") or 0),
                "duplicate": result.get("execution_status") == "blocked_duplicate",
            }
        except Exception as exc:  # keep batch evaluation resilient
            runs[transaction_id] = {
                "action": "none",
                "execution_status": f"error: {exc}",
                "stop_reason": None,
                "simulated_recovered_amount": 0.0,
                "latency_ms": 0.0,
                "duplicate": False,
            }
    return runs


def warmup_rag() -> bool:
    """Load the embedding model so batch latencies exclude cold start."""
    try:
        from app.agent.tools import retrieve_policy_chunks

        retrieve_policy_chunks("warmup payment failure recovery policy", top_k=1)
        return True
    except Exception:
        return False


def evaluate_cohort(
    source_session,
    source: str,
    limit: int,
    seed: int,
    reset_state: bool,
) -> dict[str, Any]:
    """Evaluate baseline vs agent on one labeled dataset cohort."""
    records = fetch_cohort_records(source_session, source, limit, seed)
    stripped_records = [strip_ground_truth_fields(record) for record in records]

    eval_session = build_eval_session(reset_state)
    try:
        seed_eval_cohort(eval_session, stripped_records)
        baseline_runs = run_baseline_strategy(stripped_records)
        agent_runs = run_agent_strategy(eval_session, stripped_records)
    finally:
        eval_session.close()

    return {
        "dataset_source": source,
        "cohort_size": len(records),
        "baseline": compute_cohort_metrics(records, baseline_runs),
        "agent": compute_cohort_metrics(records, agent_runs),
    }


def flatten_summary_rows(cohort_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for block in cohort_blocks:
        for strategy_key in ("baseline", "agent"):
            metrics = block[strategy_key]
            latency = metrics["recovery_latency_ms"]
            rows.append(
                {
                    "dataset_source": block["dataset_source"],
                    "strategy": "fixed_retry_baseline" if strategy_key == "baseline" else "recoverai_agent",
                    "cohort_size": metrics["cohort_size"],
                    "eligible_failed_cases": metrics["eligible_failed_cases"],
                    "revenue_at_risk": metrics["revenue_at_risk"],
                    "simulated_recovered_revenue": metrics["simulated_recovered_revenue"],
                    "recovery_rate": metrics["recovery_rate"],
                    "policy_compliance": metrics["policy_compliance"],
                    "duplicate_action_rate": metrics["duplicate_action_rate"],
                    "invalid_intervention_rate": metrics["invalid_intervention_rate"],
                    "latency_mean_ms": latency["mean"],
                    "latency_p50_ms": latency["p50"],
                    "latency_p95_ms": latency["p95"],
                    "latency_cold_start_excluded_mean_ms": latency["cold_start_excluded_mean"],
                    "stop_reason_accuracy": (
                        "" if metrics["stop_reason_accuracy"] is None else metrics["stop_reason_accuracy"]
                    ),
                    "simulated_data": True,
                    "disclaimer": SIMULATED_DISCLAIMER,
                    "policy_notice": SYNTHETIC_POLICY_NOTICE,
                }
            )
    return rows


def write_reports(
    cohort_blocks: list[dict[str, Any]],
    rag_metrics: dict[str, Any] | None,
    args: argparse.Namespace,
    report_path: Path = REPORT_PATH,
    summary_path: Path = SUMMARY_CSV_PATH,
) -> tuple[Path, Path]:
    """Write the JSON report and CSV summary with mandatory disclaimers."""
    overall_recovery = [
        block["agent"]["recovery_rate"] for block in cohort_blocks if block["cohort_size"]
    ]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evaluation_config": {
            "source": args.source,
            "limit_per_source": args.limit,
            "seed": args.seed,
            "warmup_rag": bool(args.warmup_rag),
            "reset_eval_state": bool(args.reset_eval_state),
        },
        "simulated_data": True,
        "disclaimer": SIMULATED_DISCLAIMER,
        "policy_notice": SYNTHETIC_POLICY_NOTICE,
        "retrieval_metrics": rag_metrics,
        "cohorts": cohort_blocks,
        "overall": {
            "agent_recovery_rate_across_cohorts": (
                round(statistics.fmean(overall_recovery), 4) if overall_recovery else 0.0
            ),
            "note": "Per-source blocks are never blended; this value averages labeled cohort rates only.",
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    summary_rows = flatten_summary_rows(cohort_blocks)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        writer.writerows(summary_rows)
    return report_path, summary_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RecoverAI evaluation harness")
    parser.add_argument("--source", choices=["synthetic", "kaggle", "both"], default="both")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--warmup-rag", action="store_true")
    parser.add_argument("--reset-eval-state", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, source_session=None) -> dict[str, Any]:
    args = parse_args(argv)
    sources = ["synthetic", "kaggle"] if args.source == "both" else [args.source]

    rag_metrics = None
    if args.warmup_rag:
        warmup_rag()
    rag_metrics = evaluate_retrieval_metrics()

    session = source_session or SessionLocal()
    try:
        cohort_blocks = [
            evaluate_cohort(session, source, args.limit, args.seed, args.reset_eval_state)
            for source in sources
        ]
    finally:
        if source_session is None:
            session.close()

    report_path, summary_path = write_reports(cohort_blocks, rag_metrics, args)
    print(f"Evaluation complete (simulated outcomes only, {SIMULATED_DISCLAIMER})")
    for block in cohort_blocks:
        print(
            f"  source={block['dataset_source']} cohort={block['cohort_size']} | "
            f"baseline recovery_rate={block['baseline']['recovery_rate']} compliance="
            f"{block['baseline']['policy_compliance']} invalid_intervention="
            f"{block['baseline']['invalid_intervention_rate']} || agent recovery_rate="
            f"{block['agent']['recovery_rate']} compliance={block['agent']['policy_compliance']} "
            f"invalid_intervention={block['agent']['invalid_intervention_rate']} "
            f"duplicate_rate={block['agent']['duplicate_action_rate']}"
        )
    print(f"  report={report_path}")
    print(f"  summary={summary_path}")
    return {
        "report_path": str(report_path),
        "summary_path": str(summary_path),
        "cohorts": cohort_blocks,
    }


if __name__ == "__main__":
    main()
