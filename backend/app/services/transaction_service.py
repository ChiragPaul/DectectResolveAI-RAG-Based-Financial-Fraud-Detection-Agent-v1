"""Transaction query, pagination, and idempotent CSV seeding service.

Seeding supports two labeled evaluation datasets:
- "synthetic": backend/data/synthetic_transactions.csv (TXN-* rows)
- "kaggle": backend/data/kaggle_recoverai_transactions.csv (KGL-* rows derived
  from the raw Kaggle e-commerce CSV; scenario labels are simulated).

Both datasets are synthetic/simulated evaluation data. Seeding also upserts
CustomerHistory aggregates (prior_failures_30d, chargeback_count,
customer_opted_out, and related counters) per customer.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import CustomerHistory, Transaction

BACKEND_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DEFAULT_CSV_PATH = BACKEND_DATA_DIR / "synthetic_transactions.csv"
KAGGLE_CSV_PATH = BACKEND_DATA_DIR / "kaggle_recoverai_transactions.csv"
SEED_SOURCES = {
    "synthetic": DEFAULT_CSV_PATH,
    "kaggle": KAGGLE_CSV_PATH,
}
DEFAULT_LIMIT = 50
MAX_LIMIT = 500
CUSTOMER_HISTORY_WINDOW_DAYS = 30


def seed_source_path(source: str) -> Path:
    """Return the CSV path for a seed source name, KeyError on unknown source."""
    try:
        return SEED_SOURCES[source]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported seed source {source!r}; expected one of {sorted(SEED_SOURCES)}"
        ) from exc


def _coerce_bool(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes"}


def _coerce_datetime(value: str | datetime | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def list_transactions(
    db: Session,
    *,
    payment_status: str | None = None,
    failure_category: str | None = None,
    source: str | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> tuple[list[Transaction], int]:
    """Return one page of transactions plus the total matching row count."""
    limit = max(1, min(limit, MAX_LIMIT))
    offset = max(0, offset)

    query = select(Transaction)
    if payment_status is not None:
        query = query.where(Transaction.payment_status == payment_status)
    if failure_category is not None:
        query = query.where(Transaction.failure_category == failure_category)
    if source in {"synthetic", "kaggle"}:
        prefix = "TXN-" if source == "synthetic" else "KGL-"
        query = query.where(Transaction.transaction_id.like(f"{prefix}%"))

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list(
        db.scalars(
            query.order_by(Transaction.occurred_at, Transaction.transaction_id)
            .limit(limit)
            .offset(offset)
        )
    )
    return rows, int(total)


def get_transaction(db: Session, transaction_id: str) -> Transaction | None:
    """Fetch a single transaction by its primary key, or None."""
    return db.get(Transaction, transaction_id)


def _row_source(transaction_id: str) -> str:
    """Classify a transaction ID as its dataset source label."""
    return "kaggle" if transaction_id.startswith("KGL-") else "synthetic"


class _CustomerAccumulator:
    """Per-customer aggregates collected while streaming a seed CSV."""

    def __init__(self) -> None:
        self.lifetime_value = 0.0
        self.failed = 0
        self.recovered = 0
        self.chargebacks = 0
        self.opted_out = False
        self.preferred_payment_method: str | None = None
        self.latest_at: datetime | None = None
        self.latest_method: str | None = None
        self.last_failure_at: datetime | None = None
        self.recent_failures: list[tuple[datetime, bool]] = []

    def observe(
        self,
        *,
        amount: float,
        payment_status: str,
        failure_category: str | None,
        occurred_at: datetime,
        opted_out: bool,
        payment_method: str | None,
    ) -> None:
        self.lifetime_value += amount
        if payment_status == "failed":
            self.failed += 1
            self.recent_failures.append((occurred_at, True))
            if self.last_failure_at is None or occurred_at > self.last_failure_at:
                self.last_failure_at = occurred_at
        else:
            self.recovered += 1
            self.recent_failures.append((occurred_at, False))
        if failure_category == "suspected_fraud":
            self.chargebacks += 1
        self.opted_out = self.opted_out or opted_out
        if self.latest_at is None or occurred_at >= self.latest_at:
            self.latest_at = occurred_at
            self.latest_method = payment_method

    def finalize(self) -> dict[str, Any]:
        window_start = (
            self.latest_at - timedelta(days=CUSTOMER_HISTORY_WINDOW_DAYS)
            if self.latest_at is not None
            else None
        )
        prior_failures_30d = 0
        if window_start is not None:
            prior_failures_30d = sum(
                1 for occurred_at, failed in self.recent_failures if failed and occurred_at >= window_start
            )
        return {
            "lifetime_value": round(self.lifetime_value, 2),
            "total_failed_payments": self.failed,
            "total_recovered_payments": self.recovered,
            "successful_retry_count": self.recovered,
            "prior_failures_30d": prior_failures_30d,
            "chargeback_count": self.chargebacks,
            "customer_opted_out": self.opted_out,
            "preferred_payment_method": self.latest_method,
            "last_failure_at": self.last_failure_at,
        }


def _upsert_customer_histories(db: Session, aggregates: dict[str, _CustomerAccumulator]) -> int:
    """Insert or update one CustomerHistory row per observed customer."""
    existing = {
        row.customer_id: row
        for row in db.scalars(select(CustomerHistory).where(CustomerHistory.customer_id.in_(list(aggregates))))
    }
    for customer_id, accumulator in aggregates.items():
        fields = accumulator.finalize()
        row = existing.get(customer_id)
        if row is None:
            db.add(CustomerHistory(customer_id=customer_id, **fields))
        else:
            for key, value in fields.items():
                setattr(row, key, value)
    return len(aggregates)


def seed_from_csv(
    db: Session,
    csv_path: str | Path = DEFAULT_CSV_PATH,
    *,
    source: str | None = None,
) -> dict[str, Any]:
    """Load transactions from CSV, skipping IDs already present.

    Idempotency contract: existing transaction_id rows are never modified or
    duplicated, and CustomerHistory rows are upserted (created once, then
    recomputed from the full CSV contents), so repeated calls are safe.
    """
    if source is not None and source != "custom":
        csv_path = seed_source_path(source)
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Seed CSV not found: {path}")

    existing_ids = set(db.scalars(select(Transaction.transaction_id)))
    inserted = 0
    skipped = 0
    customer_totals: dict[str, _CustomerAccumulator] = {}

    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            transaction_id = (row.get("transaction_id") or "").strip()
            if not transaction_id:
                continue

            customer_id = (row.get("customer_id") or "").strip() or "UNKNOWN"
            occurred_at = _coerce_datetime(row.get("occurred_at")) or datetime.now()
            payment_status = (row.get("payment_status") or "failed").strip()
            failure_category = (row.get("failure_category") or "").strip() or None
            amount = float(row.get("amount") or 0)
            opted_out = _coerce_bool(row.get("customer_opted_out"))
            payment_method = (row.get("payment_method") or "").strip() or None
            metadata_text = (row.get("metadata_json") or "").strip() or None

            accumulator = customer_totals.setdefault(customer_id, _CustomerAccumulator())
            accumulator.observe(
                amount=amount,
                payment_status=payment_status,
                failure_category=failure_category,
                occurred_at=occurred_at,
                opted_out=opted_out,
                payment_method=payment_method,
            )

            if transaction_id in existing_ids:
                skipped += 1
                continue

            db.add(
                Transaction(
                    transaction_id=transaction_id,
                    customer_id=customer_id,
                    merchant_id=(row.get("merchant_id") or "").strip() or "MER-01",
                    payment_status=payment_status,
                    failure_category=failure_category,
                    amount=amount,
                    currency=(row.get("currency") or "INR").strip(),
                    payment_method=payment_method,
                    attempt_count=int(row.get("attempt_count") or 1),
                    customer_opted_out=opted_out,
                    occurred_at=occurred_at,
                    ground_truth_eligible=(
                        _coerce_bool(row.get("ground_truth_eligible"))
                        if (row.get("ground_truth_eligible") or "").strip()
                        else None
                    ),
                    ground_truth_action=(row.get("ground_truth_action") or "").strip() or None,
                    ground_truth_stop_reason=(row.get("ground_truth_stop_reason") or "").strip() or None,
                    metadata_json=metadata_text,
                )
            )
            existing_ids.add(transaction_id)
            inserted += 1

    customers_upserted = _upsert_customer_histories(db, customer_totals)
    db.commit()
    return {
        "csv_rows": inserted + skipped,
        "inserted": inserted,
        "skipped": skipped,
        "customers_upserted": customers_upserted,
    }


def serialize_transaction(transaction: Transaction) -> dict[str, Any]:
    """Convert a Transaction ORM object into a JSON-safe dictionary."""
    occurred_at = transaction.occurred_at
    metadata: Any = None
    if transaction.metadata_json:
        try:
            metadata = json.loads(transaction.metadata_json)
        except (TypeError, ValueError):
            metadata = transaction.metadata_json
    return {
        "transaction_id": transaction.transaction_id,
        "customer_id": transaction.customer_id,
        "merchant_id": transaction.merchant_id,
        "payment_status": transaction.payment_status,
        "failure_category": transaction.failure_category,
        "amount": float(transaction.amount) if transaction.amount is not None else None,
        "currency": transaction.currency,
        "payment_method": transaction.payment_method,
        "attempt_count": transaction.attempt_count,
        "customer_opted_out": bool(transaction.customer_opted_out),
        "occurred_at": occurred_at.isoformat() if occurred_at is not None else None,
        "ground_truth_eligible": (
            bool(transaction.ground_truth_eligible)
            if transaction.ground_truth_eligible is not None
            else None
        ),
        "ground_truth_action": transaction.ground_truth_action,
        "ground_truth_stop_reason": transaction.ground_truth_stop_reason,
        "metadata": metadata,
        "source": _row_source(transaction.transaction_id),
    }
