"""ORM models for RecoverAI (Milestone 1).

Field names are the canonical snake_case names fixed in AGENTS.md:
transaction_id, payment_status, failure_category, amount, customer_opted_out,
attempt_count, eligibility_status, approval_status, action, stop_reason.
All column types are Postgres-compatible so the PostgreSQL migration target
needs no type rewrites.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

# Allowed enum-like values (stored as plain strings for portability).
PAYMENT_STATUSES = ("failed", "recovered")
FAILURE_CATEGORIES = (
    "temporary_failure",
    "insufficient_funds",
    "invalid_payment_method",
    "suspected_fraud",
    "repeated_failure",
)
ELIGIBILITY_STATUSES = ("eligible", "ineligible", "escalate")
APPROVAL_STATUSES = ("auto", "requires_human")
RECOVERY_ACTIONS = (
    "none",
    "retry_payment",
    "send_payment_reminder",
    "request_payment_method_update",
    "create_payment_link",
    "escalate_to_human_review",
)
STOP_REASONS = (
    "already_paid",
    "retry_limit_exceeded",
    "customer_opted_out",
    "duplicate_action_blocked",
    "not_applicable",
)


class Transaction(Base):
    """A single payment event ingested from the synthetic or live stream."""

    __tablename__ = "transactions"

    transaction_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    merchant_id: Mapped[str] = mapped_column(String(64), nullable=False, default="MER-01")
    payment_status: Mapped[str] = mapped_column(String(32), nullable=False)
    failure_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    payment_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    customer_opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    ground_truth_eligible: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ground_truth_action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ground_truth_stop_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    customer_history: Mapped["CustomerHistory | None"] = relationship(
        primaryjoin="Transaction.customer_id == CustomerHistory.customer_id",
        foreign_keys="Transaction.customer_id",
        viewonly=True,
        lazy="selectin",
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Transaction(transaction_id={self.transaction_id!r}, "
            f"payment_status={self.payment_status!r}, "
            f"failure_category={self.failure_category!r})"
        )


class CustomerHistory(Base):
    """Aggregated recovery-relevant history for one customer."""

    __tablename__ = "customer_history"

    history_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    lifetime_value: Mapped[float] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    total_failed_payments: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_recovered_payments: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    successful_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prior_failures_30d: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chargeback_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    customer_opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    preferred_payment_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"CustomerHistory(customer_id={self.customer_id!r})"


class IdempotencyRecord(Base):
    """One acquired idempotency key guarding a recovery side effect."""

    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="in_flight")
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"IdempotencyRecord(key={self.key!r}, status={self.status!r})"
        )


class RecoveryActionLog(Base):
    """Immutable audit record for every recovery decision and execution."""

    __tablename__ = "recovery_action_logs"

    log_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("transactions.transaction_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    eligibility_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approval_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    outcome_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"RecoveryActionLog(log_id={self.log_id!r}, "
            f"transaction_id={self.transaction_id!r}, action={self.action!r})"
        )
