"""Workflow tests for the RecoverAI recovery agent (Milestone 4).

Covers eligible execution, all deterministic hard stops, fraud escalation,
and duplicate-run blocking via the idempotency key. Every outcome under test
is a simulated evaluation result, never real merchant revenue.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.connection import Base, get_db  # noqa: E402
from app.database.models import IdempotencyRecord, RecoveryActionLog, Transaction  # noqa: E402
from app.main import app  # noqa: E402
from app.services import recovery_service  # noqa: E402


def add_transaction(db, transaction_id: str, **overrides) -> None:
    fields = dict(
        transaction_id=transaction_id,
        customer_id="CUS-700",
        merchant_id="MER-01",
        payment_status="failed",
        failure_category="temporary_failure",
        amount=2500.0,
        currency="INR",
        payment_method="card",
        attempt_count=1,
        customer_opted_out=False,
        ground_truth_eligible=True,
        ground_truth_action="retry_payment",
        ground_truth_stop_reason="not_applicable",
    )
    fields.update(overrides)
    db.add(Transaction(**fields))
    db.commit()


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, future=True)()
    yield session
    session.close()


def assert_audit_pipeline(result: dict) -> None:
    nodes = [entry["node"] for entry in result["audit_log"]]
    for expected in (
        "diagnose_node",
        "retrieve_policy_node",
        "decide_node",
        "validate_safety_node",
        "record_outcome_node",
    ):
        assert expected in nodes
    assert any("SYNTHETIC merchant policies" in entry["detail"] for entry in result["audit_log"])


def test_eligible_temporary_failure_executes_retry(db) -> None:
    add_transaction(db, "TXN-700001")
    result = recovery_service.run_recovery(db, "TXN-700001")

    assert result["simulated_data"] is True
    assert result["eligibility_status"] == "eligible"
    assert result["recommended_action"] == "retry_payment"
    assert result["approval_status"] == "auto"
    assert result["requires_human_escalation"] is False
    assert result["execution_status"] == "executed_simulated"
    assert result["final_payment_status"] == "recovered"
    assert result["simulated_recovered_amount"] == 2500.0
    assert result["idempotency_key"] == "TXN-700001:retry_payment:2"
    assert result["stop_reason"] is None
    assert result["latency_ms"] >= 0
    assert_audit_pipeline(result)

    log = db.scalars(select(RecoveryActionLog)).all()
    assert len(log) == 1
    assert log[0].action == "retry_payment"
    assert log[0].eligibility_status == "eligible"
    assert log[0].approval_status == "auto"
    assert log[0].idempotency_key == "TXN-700001:retry_payment:2"
    assert log[0].outcome_status == "executed_simulated"


def test_already_paid_stop(db) -> None:
    add_transaction(db, "TXN-700002", payment_status="recovered")
    result = recovery_service.run_recovery(db, "TXN-700002")

    assert result["eligibility_status"] == "ineligible"
    assert result["stop_reason"] == "already_paid"
    assert result["recommended_action"] == "none"
    assert result["execution_status"] == "skipped_ineligible"
    assert result["idempotency_key"] is None
    assert result["simulated_recovered_amount"] == 0.0
    log = db.scalars(select(RecoveryActionLog)).all()
    assert len(log) == 1 and log[0].stop_reason == "already_paid"
    assert db.scalar(select(IdempotencyRecord.key)) is None


def test_retry_limit_exceeded_stop(db) -> None:
    add_transaction(db, "TXN-700003", attempt_count=3)
    result = recovery_service.run_recovery(db, "TXN-700003")

    assert result["eligibility_status"] == "ineligible"
    assert result["stop_reason"] == "retry_limit_exceeded"
    assert result["execution_status"] == "skipped_ineligible"
    assert result["idempotency_key"] is None
    assert db.scalar(select(IdempotencyRecord.key)) is None


def test_customer_opted_out_stop(db) -> None:
    add_transaction(
        db,
        "TXN-700004",
        failure_category="insufficient_funds",
        customer_opted_out=True,
    )
    result = recovery_service.run_recovery(db, "TXN-700004")

    assert result["eligibility_status"] == "ineligible"
    assert result["stop_reason"] == "customer_opted_out"
    assert result["recommended_action"] == "none"
    assert result["execution_status"] == "skipped_ineligible"
    assert result["idempotency_key"] is None
    assert db.scalar(select(IdempotencyRecord.key)) is None


def test_suspected_fraud_escalation(db) -> None:
    add_transaction(db, "TXN-700005", failure_category="suspected_fraud")
    result = recovery_service.run_recovery(db, "TXN-700005")

    assert result["eligibility_status"] == "eligible"
    assert result["requires_human_escalation"] is True
    assert result["approval_status"] == "requires_human"
    assert result["recommended_action"] == "escalate_to_human_review"
    assert result["execution_status"] == "escalated_simulated"
    assert result["idempotency_key"] == "TXN-700005:escalate_to_human_review:2"
    assert result["simulated_recovered_amount"] == 0.0

    log = db.scalars(select(RecoveryActionLog)).all()
    assert log[0].action == "escalate_to_human_review"
    assert log[0].approval_status == "requires_human"


def test_duplicate_run_blocked_by_idempotency_key(db) -> None:
    from fastapi.testclient import TestClient

    add_transaction(db, "TXN-700006")

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            first = client.post("/recovery/run/TXN-700006")
            assert first.status_code == 200
            first_body = first.json()
            assert first_body["execution_status"] == "executed_simulated"
            assert first_body["idempotency_key"] == "TXN-700006:retry_payment:2"
            assert first_body["simulated_data"] is True

            second = client.post("/recovery/run/TXN-700006")
            assert second.status_code == 409
            second_body = second.json()
            assert second_body["execution_status"] == "blocked_duplicate"
            assert second_body["stop_reason"] == "duplicate_action_blocked"

            audit = client.get("/recovery/audit/TXN-700006")
            assert audit.status_code == 200
            records = audit.json()["records"]
            assert len(records) == 2
            assert records[0]["outcome_status"] == "executed_simulated"
            assert records[1]["stop_reason"] == "duplicate_action_blocked"
            assert records[1]["idempotency_key"] is None
            assert records[1]["outcome_status"] == "blocked_duplicate"
            assert "TXN-700006:retry_payment:2" in records[1]["outcome_detail"]

            missing_audit = client.get("/recovery/audit/TXN-799999")
            assert missing_audit.status_code == 404
            missing_run = client.post("/recovery/run/TXN-799999")
            assert missing_run.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db, None)

    keys = db.scalars(select(IdempotencyRecord.key)).all()
    assert keys == ["TXN-700006:retry_payment:2"]
