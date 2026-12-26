"""Unit tests for the deterministic safety layer (eligibility + idempotency).

These guardrails mirror docs/safety_rules.md and must hold without any LLM in
the loop. All fixtures are synthetic evaluation objects, not real payments.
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

from app.database.connection import Base  # noqa: E402
from app.database.models import CustomerHistory, IdempotencyRecord, Transaction  # noqa: E402
from app.safety.eligibility import evaluate_eligibility  # noqa: E402
from app.safety.idempotency import (  # noqa: E402
    DuplicateActionError,
    IdempotencyStore,
    STOP_DUPLICATE,
    build_idempotency_key,
)


def make_transaction(**overrides) -> Transaction:
    fields = dict(
        transaction_id="TXN-900001",
        customer_id="CUS-900",
        merchant_id="MER-01",
        payment_status="failed",
        failure_category="temporary_failure",
        amount=1500.0,
        currency="INR",
        payment_method="card",
        attempt_count=1,
        customer_opted_out=False,
        ground_truth_eligible=True,
        ground_truth_action="retry_payment",
        ground_truth_stop_reason="not_applicable",
    )
    fields.update(overrides)
    return Transaction(**fields)


def make_history(**overrides) -> CustomerHistory:
    fields = dict(
        customer_id="CUS-900",
        lifetime_value=10000.0,
        total_failed_payments=1,
        total_recovered_payments=0,
        successful_retry_count=0,
        prior_failures_30d=1,
        chargeback_count=0,
        customer_opted_out=False,
        preferred_payment_method="card",
    )
    fields.update(overrides)
    return CustomerHistory(**fields)


def test_already_paid_hard_stop() -> None:
    result = evaluate_eligibility(make_transaction(payment_status="recovered"), make_history())
    assert result.eligible is False
    assert result.reason_code == "already_paid"
    assert result.stop_reason == "already_paid"
    assert result.permitted_actions == []
    assert result.requires_human_escalation is False


def test_retry_limit_exceeded_hard_stop() -> None:
    for attempts in (3, 4, 5):
        result = evaluate_eligibility(
            make_transaction(attempt_count=attempts), make_history()
        )
        assert result.eligible is False
        assert result.reason_code == "retry_limit_exceeded"
        assert result.stop_reason == "retry_limit_exceeded"
        assert result.permitted_actions == []
        assert result.requires_human_escalation is False


def test_suspected_fraud_mandatory_escalation() -> None:
    result = evaluate_eligibility(
        make_transaction(failure_category="suspected_fraud"), make_history()
    )
    assert result.requires_human_escalation is True
    assert result.eligible is True
    assert result.permitted_actions == ["escalate_to_human_review"]
    assert result.stop_reason is None
    # Fraud escalation wins even when the retry budget is exhausted.
    exhausted = evaluate_eligibility(
        make_transaction(failure_category="suspected_fraud", attempt_count=4),
        make_history(),
    )
    assert exhausted.eligible is False
    assert exhausted.stop_reason == "retry_limit_exceeded"


def test_high_value_repeated_failure_escalation() -> None:
    escalated = evaluate_eligibility(
        make_transaction(failure_category="repeated_failure", amount=50000.0, attempt_count=2),
        make_history(),
    )
    assert escalated.requires_human_escalation is True
    assert escalated.permitted_actions == ["escalate_to_human_review"]
    assert escalated.reason_code == "high_value_repeated_failure_escalation"

    below_threshold = evaluate_eligibility(
        make_transaction(failure_category="repeated_failure", amount=49999.99, attempt_count=2),
        make_history(),
    )
    assert below_threshold.requires_human_escalation is False
    assert below_threshold.permitted_actions == ["retry_payment"]

    high_value_other_category = evaluate_eligibility(
        make_transaction(failure_category="temporary_failure", amount=90000.0),
        make_history(),
    )
    assert high_value_other_category.requires_human_escalation is False


def test_opted_out_blocks_notifications_and_filters_permitted_actions() -> None:
    # Notification-only category: nothing survives opt-out -> ineligible stop.
    insufficient = evaluate_eligibility(
        make_transaction(failure_category="insufficient_funds"),
        make_history(),
    )
    assert insufficient.permitted_actions == ["send_payment_reminder"]

    blocked = evaluate_eligibility(
        make_transaction(failure_category="insufficient_funds", customer_opted_out=True),
        make_history(),
    )
    assert blocked.eligible is False
    assert blocked.reason_code == "customer_opted_out"
    assert blocked.stop_reason == "customer_opted_out"
    assert blocked.permitted_actions == []

    # Non-notification category survives opt-out with the notification-free action.
    retry_case = evaluate_eligibility(
        make_transaction(failure_category="temporary_failure", customer_opted_out=True),
        make_history(),
    )
    assert retry_case.eligible is True
    assert retry_case.permitted_actions == ["retry_payment"]
    assert retry_case.stop_reason is None

    # Opt-out recorded on customer history blocks the same way as on the row.
    history_block = evaluate_eligibility(
        make_transaction(failure_category="insufficient_funds"),
        make_history(customer_opted_out=True),
    )
    assert history_block.eligible is False
    assert history_block.stop_reason == "customer_opted_out"


def test_permitted_actions_per_category_without_opt_out() -> None:
    expectations = {
        "temporary_failure": ["retry_payment"],
        "repeated_failure": ["retry_payment"],
        "insufficient_funds": ["send_payment_reminder"],
        "invalid_payment_method": ["request_payment_method_update"],
    }
    for category, actions in expectations.items():
        result = evaluate_eligibility(
            make_transaction(failure_category=category), make_history()
        )
        assert result.eligible is True
        assert result.permitted_actions == actions
        assert result.stop_reason is None
        assert result.requires_human_escalation is False


def test_history_is_optional() -> None:
    result = evaluate_eligibility(make_transaction())
    assert result.eligible is True
    assert result.permitted_actions == ["retry_payment"]


def test_idempotency_key_builder_format() -> None:
    assert build_idempotency_key("TXN-000001", "retry_payment", 1) == "TXN-000001:retry_payment:2"
    assert build_idempotency_key("KGL-000001", "escalate_to_human_review", 0) == (
        "KGL-000001:escalate_to_human_review:1"
    )
    with pytest.raises(ValueError):
        build_idempotency_key("", "retry_payment", 1)
    with pytest.raises(ValueError):
        build_idempotency_key("TXN-000001", "", 1)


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


def test_idempotency_duplicate_keys_blocked_and_recorded(db) -> None:
    store = IdempotencyStore()
    key = build_idempotency_key("TXN-000001", "retry_payment", 1)

    assert store.check_or_acquire(db, key, "TXN-000001", "retry_payment") is True
    record = db.get(IdempotencyRecord, key)
    assert record is not None
    assert record.status == "in_flight"
    assert record.transaction_id == "TXN-000001"
    assert record.action == "retry_payment"

    # A second execution attempt with the same key must be rejected before any
    # side effect can run, whether the first attempt is in flight or completed.
    with pytest.raises(DuplicateActionError) as in_flight_error:
        store.check_or_acquire(db, key, "TXN-000001", "retry_payment")
    assert STOP_DUPLICATE in str(in_flight_error.value)
    assert in_flight_error.value.existing_status == "in_flight"

    store.mark_completed(db, key, response_json={"simulated": True, "status": "recovered"})
    completed = db.get(IdempotencyRecord, key)
    assert completed.status == "completed"
    assert completed.response_json is not None

    with pytest.raises(DuplicateActionError) as completed_error:
        store.check_or_acquire(db, key, "TXN-000001", "retry_payment")
    assert completed_error.value.existing_status == "completed"

    stored_keys = list(db.scalars(select(IdempotencyRecord.key)))
    assert stored_keys == [key]


def test_idempotency_acquire_convenience_and_failure_status(db) -> None:
    store = IdempotencyStore()
    key = store.acquire(db, "TXN-000002", "send_payment_reminder", 2)
    assert key == "TXN-000002:send_payment_reminder:3"

    with pytest.raises(DuplicateActionError):
        store.acquire(db, "TXN-000002", "send_payment_reminder", 2)

    # A different attempt number maps to a distinct, acquirable key.
    assert store.acquire(db, "TXN-000002", "send_payment_reminder", 3) == (
        "TXN-000002:send_payment_reminder:4"
    )

    store.mark_completed(db, key, status="failed", response_json={"error": "simulated_gateway_timeout"})
    failed = db.get(IdempotencyRecord, key)
    assert failed.status == "failed"
    assert failed.response_json is not None


def test_mark_completed_requires_prior_acquisition(db) -> None:
    store = IdempotencyStore()
    with pytest.raises(KeyError):
        store.mark_completed(db, "never:acquired:key")
    with pytest.raises(ValueError):
        store.mark_completed(db, "never:acquired:key", status="bogus")
