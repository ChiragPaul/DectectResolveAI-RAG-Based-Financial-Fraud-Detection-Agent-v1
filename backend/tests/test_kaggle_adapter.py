"""Smoke tests for the Kaggle dataset adapter and its seeding behavior.

All fixtures under test are simulated evaluation datasets derived from a
public Kaggle e-commerce CSV; none of this represents real merchant revenue.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
for entry in (str(BACKEND_DIR), str(BACKEND_DIR / "scripts")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import prepare_kaggle_data as adapter  # noqa: E402
from app.database.connection import Base  # noqa: E402
from app.database.models import CustomerHistory, Transaction  # noqa: E402
from app.services import transaction_service  # noqa: E402

RAW_PATH = BACKEND_DIR / "data" / "raw" / "ecommerce_insights_v2.csv"
OUTPUT_PATH = BACKEND_DIR / "data" / "kaggle_recoverai_transactions.csv"

ALLOWED_METHODS = {"card", "upi", "netbanking", "wallet"}
ALLOWED_STOP_REASONS = {
    "already_paid",
    "retry_limit_exceeded",
    "customer_opted_out",
    "duplicate_action_blocked",
    "not_applicable",
}
ALLOWED_ACTIONS = {
    "none",
    "retry_payment",
    "send_payment_reminder",
    "request_payment_method_update",
    "create_payment_link",
    "escalate_to_human_review",
}


@pytest.fixture(scope="module")
def rows() -> list[dict[str, str]]:
    return adapter.build_rows(RAW_PATH)


def _checksum(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def test_raw_dataset_present() -> None:
    assert RAW_PATH.is_file(), f"raw Kaggle CSV missing at {RAW_PATH}"


def test_column_mapping_and_id_prefixes(rows: list[dict[str, str]]) -> None:
    assert rows, "adapter produced zero rows"
    for row in rows:
        assert row["transaction_id"].startswith("KGL-")
        assert not row["transaction_id"].startswith("TXN-")
        assert row["customer_id"].startswith("CUS-")
        assert row["merchant_id"] == "MER-01"
        assert row["currency"] == "INR"
        assert row["payment_method"] in ALLOWED_METHODS
        assert row["payment_status"] in {"failed", "recovered"}
        assert row["failure_category"] in {
            "temporary_failure",
            "insufficient_funds",
            "invalid_payment_method",
            "suspected_fraud",
            "repeated_failure",
        }
        assert row["ground_truth_stop_reason"] in ALLOWED_STOP_REASONS
        assert row["ground_truth_action"] in ALLOWED_ACTIONS
        assert float(row["amount"]) >= 0
        datetime.fromisoformat(row["occurred_at"])  # must parse as ISO-8601
        assert row["occurred_at"].endswith("+00:00")  # UTC


def test_no_collision_with_synthetic_ids(rows: list[dict[str, str]]) -> None:
    synthetic_path = BACKEND_DIR / "data" / "synthetic_transactions.csv"
    synthetic_ids = set()
    if synthetic_path.is_file():
        with synthetic_path.open("r", newline="", encoding="utf-8") as handle:
            synthetic_ids = {row["transaction_id"] for row in csv.DictReader(handle)}
    assert synthetic_ids, "synthetic dataset missing; generate it first"
    kaggle_ids = {row["transaction_id"] for row in rows}
    assert kaggle_ids.isdisjoint(synthetic_ids)
    assert len(kaggle_ids) == len(rows)  # IDs are unique within the dataset


def test_metadata_preserves_kaggle_fields(rows: list[dict[str, str]]) -> None:
    import json

    for row in rows:
        metadata = json.loads(row["metadata_json"])
        assert {"product_id", "category", "list_price_rs", "discount_pct"} <= set(metadata)


def test_deterministic_output(tmp_path: Path, rows: list[dict[str, str]]) -> None:
    rebuilt = adapter.build_rows(RAW_PATH)
    assert rebuilt == rows

    first_out = tmp_path / "first.csv"
    second_out = tmp_path / "second.csv"
    adapter.main(raw_csv_path=RAW_PATH, output_csv_path=first_out)
    adapter.main(raw_csv_path=RAW_PATH, output_csv_path=second_out)
    assert _checksum(first_out) == _checksum(second_out)
    assert _checksum(first_out) == _checksum(OUTPUT_PATH) if OUTPUT_PATH.is_file() else True


def test_edge_case_already_recovered(rows: list[dict[str, str]]) -> None:
    recovered = [r for r in rows if r["payment_status"] == "recovered"]
    assert recovered, "dataset must include already-recovered rows"
    for row in recovered:
        assert row["ground_truth_eligible"] == "False"
        assert row["ground_truth_action"] == "none"
        assert row["ground_truth_stop_reason"] == "already_paid"


def test_edge_case_opted_out(rows: list[dict[str, str]]) -> None:
    opted_out = [r for r in rows if r["customer_opted_out"] == "True"]
    assert opted_out, "dataset must include customer-opted-out rows"
    for row in opted_out:
        assert row["ground_truth_eligible"] == "False"
        assert row["ground_truth_action"] == "none"
        assert row["ground_truth_stop_reason"] == "customer_opted_out"


def test_edge_case_retry_cap(rows: list[dict[str, str]]) -> None:
    capped = [r for r in rows if r["ground_truth_stop_reason"] == "retry_limit_exceeded"]
    assert capped, "dataset must include retry-limit rows"
    for row in capped:
        assert int(row["attempt_count"]) >= 3
        assert row["ground_truth_eligible"] == "False"
        assert row["ground_truth_action"] == "none"


def test_edge_case_fraud_escalation(rows: list[dict[str, str]]) -> None:
    fraud = [r for r in rows if r["failure_category"] == "suspected_fraud"]
    assert fraud, "dataset must include suspected-fraud rows"
    for row in fraud:
        assert row["ground_truth_action"] == "escalate_to_human_review"
        assert row["ground_truth_eligible"] == "True"
        assert row["ground_truth_stop_reason"] == "not_applicable"


def test_action_alignment_per_category(rows: list[dict[str, str]]) -> None:
    eligible = [r for r in rows if r["ground_truth_eligible"] == "True"]
    assert eligible, "dataset must include eligible rows"
    expected_action = {
        "temporary_failure": "retry_payment",
        "insufficient_funds": "send_payment_reminder",
        "invalid_payment_method": "request_payment_method_update",
        "repeated_failure": "retry_payment",
    }
    for row in eligible:
        category = row["failure_category"]
        if category in expected_action:
            assert row["ground_truth_action"] == expected_action[category]


def _session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, future=True)()


def test_seed_kaggle_idempotent_with_customer_history(
    rows: list[dict[str, str]],
) -> None:
    if not OUTPUT_PATH.is_file():
        adapter.main(raw_csv_path=RAW_PATH, output_csv_path=OUTPUT_PATH)

    db = _session()
    first = transaction_service.seed_from_csv(db, source="kaggle")
    second = transaction_service.seed_from_csv(db, source="kaggle")

    assert first["inserted"] == len(rows)
    assert second["inserted"] == 0
    assert second["skipped"] == len(rows)
    assert db.scalar(select(Transaction.transaction_id).where(Transaction.transaction_id.like("TXN-%"))) is None

    history_rows = list(db.scalars(select(CustomerHistory)))
    assert len(history_rows) == len({r["customer_id"] for r in rows})
    for history in history_rows:
        assert history.prior_failures_30d >= 0
        assert history.chargeback_count >= 0
        assert isinstance(history.customer_opted_out, bool)
    opted_customers = {
        h.customer_id for h in history_rows if h.customer_opted_out
    }
    csv_opted = {r["customer_id"] for r in rows if r["customer_opted_out"] == "True"}
    assert opted_customers == csv_opted
    db.close()
