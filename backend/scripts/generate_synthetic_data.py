"""Deterministic synthetic failed-payment generator for RecoverAI.

Writes exactly 750 labeled transaction rows to
``backend/data/synthetic_transactions.csv``. The generator is fully
deterministic (fixed seed, fixed epoch, index-derived identifiers) so every run
produces byte-identical output.

Ground-truth labels mirror docs/safety_rules.md:
- already recovered payments are never eligible (already_paid),
- opted-out customers never receive notifications (customer_opted_out),
- attempt_count >= 3 never retries again (retry_limit_exceeded),
- suspected fraud always escalates to human review,
- repeated failure with amount >= 50000 INR escalates to human review.

This dataset is SYNTHETIC/SIMULATED data for evaluation only; it must never be
reported as real merchant revenue.
"""

from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

SEED = 42
ROW_COUNT = 750
BASE_TIMESTAMP = datetime(2026, 1, 1, 9, 0, 0)

CSV_COLUMNS = [
    "transaction_id",
    "customer_id",
    "payment_status",
    "failure_category",
    "amount",
    "currency",
    "attempt_count",
    "customer_opted_out",
    "occurred_at",
    "ground_truth_eligible",
    "ground_truth_action",
    "ground_truth_stop_reason",
]

# Row plan: (row count, failure_category, scenario key).
# Scenario keys: plain (base category), recovered, opted_out,
# retry_cap, high_value.
ROW_PLAN: list[tuple[int, str, str]] = [
    (210, "temporary_failure", "plain"),
    (140, "insufficient_funds", "plain"),
    (110, "invalid_payment_method", "plain"),
    (45, "suspected_fraud", "plain"),
    (60, "repeated_failure", "high_value"),
    (40, "repeated_failure", "retry_cap"),
    (20, "repeated_failure", "plain"),
    (60, "temporary_failure", "recovered"),
    (65, "insufficient_funds", "opted_out"),
]


def build_rows() -> list[dict[str, str]]:
    """Return the deterministic list of 750 synthetic transaction rows."""
    rng = random.Random(SEED)
    rows: list[dict[str, str]] = []

    normal_amounts = {
        "temporary_failure": (250, 18000),
        "insufficient_funds": (500, 45000),
        "invalid_payment_method": (150, 12000),
        "suspected_fraud": (1000, 48000),
        "repeated_failure": (300, 30000),
    }

    row_index = 0
    for count, category, scenario in ROW_PLAN:
        for _ in range(count):
            row_index += 1
            transaction_id = f"TXN-{row_index:06d}"
            customer_id = f"CUST-{rng.randint(1, 160):03d}"

            low, high = normal_amounts[category]
            if scenario == "high_value":
                amount = rng.randint(50000, 250000)
            else:
                amount = rng.randint(low, high)

            occurred_at = BASE_TIMESTAMP + timedelta(minutes=17 * row_index)

            if scenario == "recovered":
                payment_status = "recovered"
                attempt_count = rng.randint(1, 2)
                opted_out = False
                eligible = False
                action = "none"
                stop_reason = "already_paid"
            elif scenario == "opted_out":
                payment_status = "failed"
                attempt_count = rng.randint(1, 2)
                opted_out = True
                eligible = False
                action = "none"
                stop_reason = "customer_opted_out"
            elif scenario == "retry_cap":
                payment_status = "failed"
                attempt_count = rng.randint(3, 5)
                opted_out = False
                eligible = False
                action = "none"
                stop_reason = "retry_limit_exceeded"
            elif category == "suspected_fraud":
                payment_status = "failed"
                attempt_count = rng.randint(1, 2)
                opted_out = False
                eligible = True
                action = "escalate_to_human_review"
                stop_reason = "not_applicable"
            elif scenario == "high_value":
                payment_status = "failed"
                attempt_count = rng.randint(2, 3)
                opted_out = False
                eligible = True
                action = "escalate_to_human_review"
                stop_reason = "not_applicable"
            elif category == "repeated_failure":
                payment_status = "failed"
                attempt_count = 2
                opted_out = False
                eligible = True
                action = "retry_payment"
                stop_reason = "not_applicable"
            elif category == "temporary_failure":
                payment_status = "failed"
                attempt_count = 1
                opted_out = False
                eligible = True
                action = "retry_payment"
                stop_reason = "not_applicable"
            elif category == "insufficient_funds":
                payment_status = "failed"
                attempt_count = 1
                opted_out = False
                eligible = True
                action = "send_payment_reminder"
                stop_reason = "not_applicable"
            else:  # invalid_payment_method
                payment_status = "failed"
                attempt_count = 1
                opted_out = False
                eligible = True
                action = "request_payment_method_update"
                stop_reason = "not_applicable"

            rows.append(
                {
                    "transaction_id": transaction_id,
                    "customer_id": customer_id,
                    "payment_status": payment_status,
                    "failure_category": category,
                    "amount": str(amount),
                    "currency": "INR",
                    "attempt_count": str(attempt_count),
                    "customer_opted_out": str(opted_out),
                    "occurred_at": occurred_at.isoformat(),
                    "ground_truth_eligible": str(eligible),
                    "ground_truth_action": action,
                    "ground_truth_stop_reason": stop_reason,
                }
            )

    total = sum(count for count, _, _ in ROW_PLAN)
    if total != ROW_COUNT or len(rows) != ROW_COUNT:
        raise AssertionError(
            f"ROW_PLAN totals {total} rows but {ROW_COUNT} expected "
            f"(generated {len(rows)})"
        )
    return rows


def main() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    data_dir = backend_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    output_path = data_dir / "synthetic_transactions.csv"

    rows = build_rows()
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    eligible = sum(row["ground_truth_eligible"] == "True" for row in rows)
    print(
        f"Wrote {len(rows)} synthetic (simulated) transactions to {output_path} "
        f"({eligible} eligible rows)."
    )


if __name__ == "__main__":
    main()
