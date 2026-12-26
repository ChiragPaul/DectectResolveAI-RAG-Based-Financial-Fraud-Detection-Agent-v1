"""Deterministic eligibility gate for RecoverAI recovery actions.

This module is the single source of truth for the hard financial guardrails
mirrored from docs/safety_rules.md. It is pure Python and deterministic: the
LLM may explain these outcomes, but it can never override them.

Rules enforced here (in evaluation order):
1. payment_status == "recovered"        -> hard stop already_paid.
2. attempt_count >= 3                   -> hard stop retry_limit_exceeded.
3. failure_category == "suspected_fraud"-> mandatory human escalation.
4. amount >= 50000 INR with
   failure_category == "repeated_failure"-> mandatory human escalation.
5. customer_opted_out (transaction or
   customer_history)                    -> notification actions are blocked;
   when nothing else is permitted the case stops with customer_opted_out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

RETRY_ATTEMPT_LIMIT = 3
HIGH_VALUE_THRESHOLD_INR = 50000

ELIGIBLE_REASON = "eligible"
STOP_ALREADY_PAID = "already_paid"
STOP_RETRY_LIMIT = "retry_limit_exceeded"
STOP_OPTED_OUT = "customer_opted_out"

REASON_ALREADY_PAID = "already_paid"
REASON_RETRY_LIMIT = "retry_limit_exceeded"
REASON_OPTED_OUT = "customer_opted_out"
REASON_SUSPECTED_FRAUD = "suspected_fraud_escalation"
REASON_HIGH_VALUE = "high_value_repeated_failure_escalation"

ACTION_ESCALATE = "escalate_to_human_review"
ACTION_NONE = "none"

# Actions that contact the customer; blocked entirely when opted out.
NOTIFICATION_ACTIONS = frozenset({"send_payment_reminder", "notify_customer"})

# Base permitted action per failure category for eligible, non-escalated cases.
CATEGORY_ACTIONS: dict[str, tuple[str, ...]] = {
    "temporary_failure": ("retry_payment",),
    "repeated_failure": ("retry_payment",),
    "insufficient_funds": ("send_payment_reminder",),
    "invalid_payment_method": ("request_payment_method_update",),
}


@dataclass(frozen=True)
class EligibilityResult:
    """Typed outcome of the deterministic eligibility evaluation."""

    eligible: bool
    reason_code: str
    stop_reason: str | None
    requires_human_escalation: bool
    permitted_actions: list[str] = field(default_factory=list)


def _field(source: Any, name: str, default: Any = None) -> Any:
    """Read attribute-style or dict-style transaction/history fields."""
    if source is None:
        return default
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def evaluate_eligibility(transaction: Any, customer_history: Any = None) -> EligibilityResult:
    """Evaluate all deterministic guardrails for one failed payment event.

    Accepts ORM objects or plain dicts exposing the canonical field names
    (payment_status, failure_category, amount, attempt_count,
    customer_opted_out) and, optionally, customer history carrying
    customer_opted_out.
    """
    payment_status = str(_field(transaction, "payment_status") or "")
    attempt_count = int(_field(transaction, "attempt_count", 0) or 0)
    failure_category = _field(transaction, "failure_category")
    amount = _field(transaction, "amount", 0) or 0

    opted_out = bool(_field(transaction, "customer_opted_out", False))
    history_opted_out = bool(_field(customer_history, "customer_opted_out", False))
    opted_out = opted_out or history_opted_out

    # Hard stop 1: the payment has already been recovered/paid.
    if payment_status == "recovered":
        return EligibilityResult(
            eligible=False,
            reason_code=REASON_ALREADY_PAID,
            stop_reason=STOP_ALREADY_PAID,
            requires_human_escalation=False,
            permitted_actions=[],
        )

    # Hard stop 2: retry budget exhausted.
    if attempt_count >= RETRY_ATTEMPT_LIMIT:
        return EligibilityResult(
            eligible=False,
            reason_code=REASON_RETRY_LIMIT,
            stop_reason=STOP_RETRY_LIMIT,
            requires_human_escalation=False,
            permitted_actions=[],
        )

    # Mandatory escalation 1: suspected fraud never auto-acts.
    if failure_category == "suspected_fraud":
        return EligibilityResult(
            eligible=True,
            reason_code=REASON_SUSPECTED_FRAUD,
            stop_reason=None,
            requires_human_escalation=True,
            permitted_actions=[ACTION_ESCALATE],
        )

    # Mandatory escalation 2: high-value repeated failure.
    if failure_category == "repeated_failure" and float(amount) >= HIGH_VALUE_THRESHOLD_INR:
        return EligibilityResult(
            eligible=True,
            reason_code=REASON_HIGH_VALUE,
            stop_reason=None,
            requires_human_escalation=True,
            permitted_actions=[ACTION_ESCALATE],
        )

    permitted: list[str] = list(CATEGORY_ACTIONS.get(str(failure_category), ()))

    # Hard stop 3: opt-out blocks every notification action.
    if opted_out:
        permitted = [action for action in permitted if action not in NOTIFICATION_ACTIONS]
        if not permitted:
            return EligibilityResult(
                eligible=False,
                reason_code=REASON_OPTED_OUT,
                stop_reason=STOP_OPTED_OUT,
                requires_human_escalation=False,
                permitted_actions=[],
            )
        return EligibilityResult(
            eligible=True,
            reason_code=ELIGIBLE_REASON,
            stop_reason=None,
            requires_human_escalation=False,
            permitted_actions=permitted,
        )

    return EligibilityResult(
        eligible=True,
        reason_code=ELIGIBLE_REASON,
        stop_reason=None,
        requires_human_escalation=False,
        permitted_actions=permitted,
    )
