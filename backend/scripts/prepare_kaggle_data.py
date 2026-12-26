"""Kaggle dataset adapter for RecoverAI (E-Commerce Customer Analytics V2).

Reads the untouched raw download at
``backend/data/raw/ecommerce_insights_v2.csv`` and produces a RecoverAI-shaped
labeled dataset at ``backend/data/kaggle_recoverai_transactions.csv``.

Determinism: a single ``random.Random(42)`` instance drives every derived
field, and every other value comes straight from the raw CSV, so repeated runs
produce byte-identical output. Idempotent: the output file is simply
overwritten with identical content.

Column mapping (raw -> RecoverAI):
- User_ID            -> customer_id ("CUS-<id>")
- Final_Price(Rs.)   -> amount (falls back to "Price (Rs.)" when missing)
- Payment_Method     -> payment_method normalized to card|upi|netbanking|wallet
                        (unsupported methods, e.g. Cash on Delivery, are
                        dropped and counted in the printed summary)
- Purchase_Date      -> occurred_at (ISO-8601 UTC, source format DD-MM-YYYY)
- Product_ID, Category, Price (Rs.), Discount (%)
                     -> preserved verbatim inside metadata_json

RecoverAI fields added per docs/safety_rules.md ground truth:
- transaction_id "KGL-<n>" (never collides with synthetic "TXN-<n>")
- merchant_id "MER-01", currency "INR"
- failure_category, payment_status, attempt_count, customer_opted_out
- ground_truth_eligible / ground_truth_action / ground_truth_stop_reason

All output rows are DERIVED, SIMULATED evaluation data. They are not real
merchant payment outcomes and must never be reported as recovered revenue.
"""

from __future__ import annotations

import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SEED = 42
MERCHANT_ID = "MER-01"
CURRENCY = "INR"

BACKEND_DIR = Path(__file__).resolve().parents[1]
RAW_CSV_PATH = BACKEND_DIR / "data" / "raw" / "ecommerce_insights_v2.csv"
OUTPUT_CSV_PATH = BACKEND_DIR / "data" / "kaggle_recoverai_transactions.csv"

OUTPUT_COLUMNS = [
    "transaction_id",
    "customer_id",
    "merchant_id",
    "payment_status",
    "failure_category",
    "amount",
    "currency",
    "payment_method",
    "attempt_count",
    "customer_opted_out",
    "occurred_at",
    "ground_truth_eligible",
    "ground_truth_action",
    "ground_truth_stop_reason",
    "metadata_json",
]

# Normalization map for raw Payment_Method values. Anything not covered here is
# either already normalized (passed through lowercased) or dropped.
PAYMENT_METHOD_MAP = {
    "credit card": "card",
    "debit card": "card",
    "card": "card",
    "upi": "upi",
    "net banking": "netbanking",
    "netbanking": "netbanking",
    "wallet": "wallet",
}
SUPPORTED_METHODS = {"card", "upi", "netbanking", "wallet"}
DROPPED_METHODS = {"cash on delivery", "cod", "cheque"}

# Scenario weights for the single rng.random() draw per kept row.
SCENARIO_PLAN = [
    ("already_recovered", 0.08),
    ("opted_out", 0.08),
    ("retry_cap", 0.06),
    ("suspected_fraud", 0.02),
    ("repeated_failure", 0.10),
    ("recoverable", 0.66),
]
# Category weights inside the "recoverable" scenario.
RECOVERABLE_CATEGORIES = [
    ("temporary_failure", 0.45),
    ("insufficient_funds", 0.30),
    ("invalid_payment_method", 0.25),
]
# Category weights inside the "already_recovered" scenario (already recovered
# rows still carry the failure category that originally failed).
RECOVERED_CATEGORIES = [
    ("temporary_failure", 0.40),
    ("insufficient_funds", 0.30),
    ("invalid_payment_method", 0.30),
]

# High-value escalation threshold from docs/safety_rules.md (INR).
HIGH_VALUE_THRESHOLD = 50000


def _find_column(fieldnames: list[str], wanted: str) -> str | None:
    """Return the actual header matching ``wanted`` ignoring case/spaces."""
    wanted_norm = wanted.replace(" ", "").lower()
    for name in fieldnames:
        if name.replace(" ", "").lower() == wanted_norm:
            return name
    return None


def _normalize_payment_method(raw: str | None) -> str | None:
    """Map a raw Payment_Method to card|upi|netbanking|wallet, or None to drop."""
    key = (raw or "").strip().lower()
    if not key:
        return None
    if key in DROPPED_METHODS:
        return None
    mapped = PAYMENT_METHOD_MAP.get(key)
    if mapped is not None:
        return mapped
    if key in SUPPORTED_METHODS:
        return key
    return None  # unknown method -> dropped and counted


def _parse_purchase_date(raw: str) -> datetime | None:
    """Parse DD-MM-YYYY purchase dates into a tz-aware UTC datetime."""
    text = (raw or "").strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _pick_weighted(rng: random.Random, pairs: list[tuple[str, float]]) -> str:
    """Pick a key by cumulative weight using one rng.random() call."""
    draw = rng.random()
    cumulative = 0.0
    for key, weight in pairs:
        cumulative += weight
        if draw < cumulative:
            return key
    return pairs[-1][0]


def _ground_truth_for(
    scenario: str,
    category: str,
    attempt_count: int,
    amount: float,
    opted_out: bool,
) -> tuple[str, bool, str, str]:
    """Return (payment_status, eligible, action, stop_reason) ground truth."""
    if scenario == "already_recovered":
        return "recovered", False, "none", "already_paid"
    if scenario == "opted_out" or opted_out:
        return "failed", False, "none", "customer_opted_out"
    if scenario == "retry_cap" or attempt_count >= 3:
        return "failed", False, "none", "retry_limit_exceeded"
    if category == "suspected_fraud":
        return "failed", True, "escalate_to_human_review", "not_applicable"
    if category == "repeated_failure" and amount >= HIGH_VALUE_THRESHOLD:
        return "failed", True, "escalate_to_human_review", "not_applicable"
    if category == "repeated_failure":
        return "failed", True, "retry_payment", "not_applicable"
    if category == "temporary_failure":
        return "failed", True, "retry_payment", "not_applicable"
    if category == "insufficient_funds":
        return "failed", True, "send_payment_reminder", "not_applicable"
    return "failed", True, "request_payment_method_update", "not_applicable"


def build_rows(raw_csv_path: Path = RAW_CSV_PATH) -> list[dict[str, str]]:
    """Read the raw Kaggle CSV and return RecoverAI-shaped deterministic rows."""
    if not raw_csv_path.is_file():
        raise FileNotFoundError(f"Raw Kaggle CSV not found: {raw_csv_path}")

    rng = random.Random(SEED)
    rows: list[dict[str, str]] = []
    kept_rows = 0

    with raw_csv_path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        col_user = _find_column(fieldnames, "User_ID")
        col_product = _find_column(fieldnames, "Product_ID")
        col_category = _find_column(fieldnames, "Category")
        col_price = _find_column(fieldnames, "Price (Rs.)")
        col_discount = _find_column(fieldnames, "Discount (%)")
        col_final = _find_column(fieldnames, "Final_Price(Rs.)")
        col_method = _find_column(fieldnames, "Payment_Method")
        col_date = _find_column(fieldnames, "Purchase_Date")
        if not col_user or not col_method or not col_date:
            raise ValueError(f"Required columns missing from raw CSV: {fieldnames}")

        for raw in reader:
            method = _normalize_payment_method(raw.get(col_method))
            if method is None:
                continue

            occurred_at = _parse_purchase_date(raw.get(col_date))
            if occurred_at is None:
                continue

            amount_text = (raw.get(col_final) or "").strip() if col_final else ""
            if not amount_text:
                amount_text = (raw.get(col_price) or "0").strip()
            amount = round(float(amount_text or 0), 2)

            user_id = (raw.get(col_user) or "").strip()
            customer_id = f"CUS-{user_id}" if user_id else "CUS-UNKNOWN"

            kept_rows += 1
            index = kept_rows  # stable across runs because input order is fixed
            occurred_at = occurred_at + timedelta(minutes=(index * 7) % 1440)

            scenario = _pick_weighted(rng, SCENARIO_PLAN)
            opted_out = scenario == "opted_out"
            if scenario == "retry_cap":
                attempt_count = rng.randint(3, 5)
            elif scenario == "repeated_failure":
                attempt_count = 2
            elif scenario == "already_recovered":
                attempt_count = rng.randint(1, 2)
            else:
                attempt_count = 1

            if scenario == "suspected_fraud":
                category = "suspected_fraud"
            elif scenario == "repeated_failure":
                category = "repeated_failure"
            elif scenario == "recoverable":
                category = _pick_weighted(rng, RECOVERABLE_CATEGORIES)
            elif scenario == "already_recovered":
                category = _pick_weighted(rng, RECOVERED_CATEGORIES)
            else:  # opted_out / retry_cap rows keep a plausible failure category
                category = _pick_weighted(rng, RECOVERABLE_CATEGORIES)

            payment_status, eligible, action, stop_reason = _ground_truth_for(
                scenario, category, attempt_count, amount, opted_out
            )

            metadata: dict[str, Any] = {
                "category": (raw.get(col_category) or "").strip(),
                "discount_pct": (raw.get(col_discount) or "").strip(),
                "list_price_rs": (raw.get(col_price) or "").strip(),
                "payment_method_raw": (raw.get(col_method) or "").strip(),
                "product_id": (raw.get(col_product) or "").strip(),
            }

            rows.append(
                {
                    "transaction_id": f"KGL-{index:06d}",
                    "customer_id": customer_id,
                    "merchant_id": MERCHANT_ID,
                    "payment_status": payment_status,
                    "failure_category": category,
                    "amount": f"{amount:.2f}",
                    "currency": CURRENCY,
                    "payment_method": method,
                    "attempt_count": str(attempt_count),
                    "customer_opted_out": str(opted_out),
                    "occurred_at": occurred_at.isoformat(),
                    "ground_truth_eligible": str(eligible),
                    "ground_truth_action": action,
                    "ground_truth_stop_reason": stop_reason,
                    "metadata_json": json.dumps(metadata, sort_keys=True, separators=(",", ":")),
                }
            )

    return rows


def summarize(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Build the coverage/edge-case summary for the printed report."""
    eligible = [r for r in rows if r["ground_truth_eligible"] == "True"]
    summary: dict[str, Any] = {
        "total_rows": len(rows),
        "eligible_rows": len(eligible),
        "by_payment_status": {},
        "by_failure_category": {},
        "by_stop_reason": {},
        "by_action": {},
        "by_payment_method": {},
        "opted_out_rows": 0,
        "retry_cap_rows": 0,
        "high_value_escalations": 0,
        "id_prefixes": sorted({r["transaction_id"][:4] for r in rows}),
    }
    for row in rows:
        for key, column in (
            ("by_payment_status", "payment_status"),
            ("by_failure_category", "failure_category"),
            ("by_stop_reason", "ground_truth_stop_reason"),
            ("by_action", "ground_truth_action"),
            ("by_payment_method", "payment_method"),
        ):
            value = row[column]
            summary[key][value] = summary[key].get(value, 0) + 1
        if row["customer_opted_out"] == "True":
            summary["opted_out_rows"] += 1
        if row["ground_truth_stop_reason"] == "retry_limit_exceeded":
            summary["retry_cap_rows"] += 1
        if (
            row["failure_category"] == "repeated_failure"
            and float(row["amount"]) >= HIGH_VALUE_THRESHOLD
            and row["ground_truth_action"] == "escalate_to_human_review"
        ):
            summary["high_value_escalations"] += 1
    return summary


def _print_summary(summary: dict[str, Any], drop_info: dict[str, Any]) -> None:
    print("Kaggle adapter coverage summary (SIMULATED data, not real revenue):")
    for key in (
        "raw_rows",
        "kept_rows",
        "dropped_rows",
        "dropped_methods",
        "final_price_fallbacks",
    ):
        print(f"  {key}: {drop_info.get(key, summary.get(key))}")
    for key in (
        "total_rows",
        "eligible_rows",
        "by_payment_status",
        "by_failure_category",
        "by_payment_method",
        "by_action",
        "by_stop_reason",
        "opted_out_rows",
        "retry_cap_rows",
        "high_value_escalations",
        "id_prefixes",
    ):
        print(f"  {key}: {summary[key]}")


def _collect_drop_info(raw_csv_path: Path) -> dict[str, Any]:
    """Recount raw-file drop/fallback statistics for the printed summary."""
    drop_counts: dict[str, int] = {}
    dropped_rows = 0
    kept_rows = 0
    missing_final_price = 0

    with raw_csv_path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        col_final = _find_column(fieldnames, "Final_Price(Rs.)")
        col_method = _find_column(fieldnames, "Payment_Method")
        col_date = _find_column(fieldnames, "Purchase_Date")
        for raw in reader:
            if _normalize_payment_method(raw.get(col_method)) is None:
                raw_method = (raw.get(col_method) or "unknown").strip()
                drop_counts[raw_method] = drop_counts.get(raw_method, 0) + 1
                dropped_rows += 1
                continue
            if _parse_purchase_date(raw.get(col_date)) is None:
                drop_counts["unparseable_purchase_date"] = (
                    drop_counts.get("unparseable_purchase_date", 0) + 1
                )
                dropped_rows += 1
                continue
            kept_rows += 1
            if col_final and not (raw.get(col_final) or "").strip():
                missing_final_price += 1

    return {
        "raw_rows": dropped_rows + kept_rows,
        "kept_rows": kept_rows,
        "dropped_rows": dropped_rows,
        "dropped_methods": drop_counts,
        "final_price_fallbacks": missing_final_price,
    }


def main(raw_csv_path: Path = RAW_CSV_PATH, output_csv_path: Path = OUTPUT_CSV_PATH) -> None:
    """Run the deterministic, idempotent adaptation and print the summary."""
    rows = build_rows(raw_csv_path)
    drop_info = _collect_drop_info(raw_csv_path)

    output_csv_path.parent.mkdir(parents=True, exist_ok=True)
    with output_csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    _print_summary(summarize(rows), drop_info)
    print(f"Wrote {len(rows)} kaggle-derived simulated rows to {output_csv_path}")


if __name__ == "__main__":
    main()

