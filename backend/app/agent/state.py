"""Recovery workflow state schema for the RecoverAI LangGraph agent.

RecoveryState is a TypedDict whose list fields (retrieved_policies,
audit_log) use Annotated reducer semantics so LangGraph appends node outputs
instead of overwriting them.

Ground truth labels (ground_truth_eligible / ground_truth_action /
ground_truth_stop_reason) are NEVER part of this state: they are evaluation
labels and must stay invisible to the agent at decision time.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Optional, TypedDict


class RecoveryState(TypedDict, total=False):
    """Mutable state flowing through diagnose -> ... -> record_outcome nodes."""

    transaction_id: str
    customer_id: str
    amount: float
    currency: str
    payment_method: Optional[str]
    failure_category: Optional[str]
    payment_status: str
    attempt_count: int
    customer_opted_out: bool
    customer_history: dict[str, Any]

    retrieved_policies: Annotated[list[dict[str, Any]], operator.add]
    policy_citations: list[dict[str, Any]]

    recommended_action: str
    rationale: str

    eligibility_status: str
    stop_reason: Optional[str]
    requires_human_escalation: bool
    permitted_actions: list[str]
    approval_status: str

    idempotency_key: Optional[str]
    execution_status: str
    final_payment_status: str
    simulated_recovered_amount: float

    latency_ms: float
    audit_log: Annotated[list[dict[str, Any]], operator.add]

    # Internal bookkeeping keys (never ground_truth_* evaluation labels).
    reason_code: Optional[str]
    workflow_started_ms: float
    recovery_log_payload: dict[str, Any]
