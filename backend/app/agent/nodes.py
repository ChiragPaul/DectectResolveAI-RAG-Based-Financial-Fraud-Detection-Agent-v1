"""LangGraph node implementations for the RecoverAI recovery workflow.

Node order: diagnose_node -> retrieve_policy_node -> decide_node ->
validate_safety_node -> execute_node -> record_outcome_node.

Safety invariant: every deterministic guardrail outcome comes from
app.safety.eligibility inside validate_safety_node and the idempotency store
inside execute_node. The Gemini call in decide_node only proposes an action
and rationale; validate_safety_node deterministically overrides it whenever
the proposal conflicts with the safety engine.

All execution results are SIMULATED sandbox outcomes, never real merchant
revenue, and every audit trail carries that notice.
"""

from __future__ import annotations

import json
import os
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.agent.state import RecoveryState
from app.agent.tools import (
    ACTION_TO_TOOL,
    KNOWN_ACTIONS,
    escalate_case_action,
    get_customer_history_record,
    get_transaction_record,
    retrieve_policy_chunks,
    run_eligibility_check,
)
from app.safety.idempotency import DuplicateActionError, build_idempotency_key

_DB: ContextVar[Session | None] = ContextVar("recoverai_agent_db", default=None)

SYNTHETIC_POLICY_NOTICE = (
    "Policy citations reference SYNTHETIC merchant policies for RecoverAI "
    "evaluation (not official Razorpay policy); all outcomes are simulated."
)


def set_workflow_db(db: Session) -> None:
    """Bind the SQLAlchemy session the workflow nodes should use."""
    _DB.set(db)


def _db() -> Session:
    db = _DB.get()
    if db is None:
        raise RuntimeError("Workflow DB session not set; call set_workflow_db first")
    return db


def _audit(node: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {
        "node": node,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "detail": detail,
        **extra,
    }


# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------

def diagnose_node(state: RecoveryState) -> dict[str, Any]:
    """Load the transaction and customer history; ground truth stays hidden."""
    transaction_id = state["transaction_id"]
    record = get_transaction_record(_db(), transaction_id)
    if record is None:
        raise KeyError(f"Transaction {transaction_id!r} not found")

    history = get_customer_history_record(_db(), record["customer_id"])
    return {
        **{key: record[key] for key in (
            "customer_id",
            "amount",
            "currency",
            "payment_method",
            "failure_category",
            "payment_status",
            "attempt_count",
            "customer_opted_out",
        )},
        "customer_history": history,
        "audit_log": [
            _audit(
                "diagnose_node",
                "Loaded transaction and customer history (ground-truth labels excluded).",
                failure_category=record["failure_category"],
                payment_status=record["payment_status"],
                attempt_count=record["attempt_count"],
            )
        ],
    }


def _retrieval_query(state: RecoveryState) -> str:
    parts = [
        str(state.get("payment_status") or ""),
        str(state.get("failure_category") or ""),
        "payment failure recovery policy",
    ]
    if state.get("customer_opted_out"):
        parts.append("customer opted out of notifications")
    if state.get("attempt_count", 0) >= 3:
        parts.append("retry attempt limit")
    if float(state.get("amount") or 0) >= 50000:
        parts.append("high value escalation")
    return " ".join(parts)


def retrieve_policy_node(state: RecoveryState) -> dict[str, Any]:
    """Retrieve top-k policy chunks from the synthetic policy corpus."""
    chunks = retrieve_policy_chunks(_retrieval_query(state), top_k=3)
    compact = [
        {
            "source_doc": chunk.get("source_doc"),
            "section": chunk.get("section"),
            "similarity": chunk.get("similarity"),
            "text": chunk.get("text"),
        }
        for chunk in chunks
    ]
    return {
        "retrieved_policies": compact,
        "audit_log": [
            _audit(
                "retrieve_policy_node",
                f"Retrieved {len(compact)} synthetic policy chunks.",
                retrieved_docs=sorted({c.get("source_doc") for c in compact if c.get("source_doc")}),
            )
        ],
    }


def _gemini_propose(state: RecoveryState) -> dict[str, Any] | None:
    """Ask Gemini for a structured action proposal; None when unavailable."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None
    try:
        import google.generativeai as genai

        genai.configure(api_key=api_key)
        candidates = [action for action in KNOWN_ACTIONS if action != "none"]
        prompt = (
            "You are the RecoverAI recovery decision module. Choose exactly one "
            f"action from {candidates} for this failed payment, grounded ONLY in "
            "the retrieved synthetic merchant policy excerpts below. Return strict "
            "JSON with keys action, rationale, citations (list of "
            "source_doc/section objects).\n\n"
            f"Transaction: {json.dumps({k: state.get(k) for k in ('failure_category', 'payment_status', 'attempt_count', 'amount', 'customer_opted_out')})}\n"
            f"Retrieved policy chunks: {json.dumps(state.get('retrieved_policies', [])[:3])}\n"
            "Reminder: these policies are synthetic merchant policies for RecoverAI "
            "evaluation, not official Razorpay policy."
        )
        model = genai.GenerativeModel("gemini-2.0-flash")
        response = model.generate_content(prompt)
        payload = json.loads(
            response.text.strip().removeprefix("```json").removesuffix("```").strip()
        )
        if payload.get("action") in KNOWN_ACTIONS:
            return payload
        return None
    except Exception:
        return None


def _fallback_proposal(state: RecoveryState) -> dict[str, Any]:
    """Deterministic offline proposal mirroring the policy category map."""
    category = state.get("failure_category")
    category_action = {
        "temporary_failure": "retry_payment",
        "repeated_failure": "retry_payment",
        "insufficient_funds": "send_payment_reminder",
        "invalid_payment_method": "request_payment_method_update",
        "suspected_fraud": "escalate_to_human_review",
    }
    action = category_action.get(str(category), "none")
    return {
        "action": action,
        "rationale": (
            f"Deterministic policy map selected {action} for failure_category "
            f"{category!r} (offline fallback; synthetic policy corpus)."
        ),
    }


def decide_node(state: RecoveryState) -> dict[str, Any]:
    """Propose an action (Gemini when configured, deterministic fallback)."""
    proposal = _gemini_propose(state) or _fallback_proposal(state)
    retrieved = state.get("retrieved_policies", [])
    citations = [
        {"source_doc": chunk.get("source_doc"), "section": chunk.get("section")}
        for chunk in retrieved[:3]
        if chunk.get("source_doc")
    ]
    decision_source = "gemini_structured_output" if os.getenv("GEMINI_API_KEY") else "deterministic_fallback"
    return {
        "recommended_action": proposal.get("action") or "none",
        "rationale": proposal.get("rationale") or "No rationale returned.",
        "policy_citations": citations,
        "audit_log": [
            _audit(
                "decide_node",
                f"Action proposal produced via {decision_source}.",
                recommended_action=proposal.get("action"),
                citations=citations,
            )
        ],
    }


def validate_safety_node(state: RecoveryState) -> dict[str, Any]:
    """Run the deterministic safety engine and override the LLM if needed."""
    transaction_record = {
        "payment_status": state.get("payment_status"),
        "failure_category": state.get("failure_category"),
        "amount": state.get("amount", 0),
        "attempt_count": state.get("attempt_count", 0),
        "customer_opted_out": state.get("customer_opted_out", False),
    }
    result = run_eligibility_check(
        transaction_record, state.get("customer_history") or None
    )

    recommended = state.get("recommended_action") or "none"
    override_reason = None
    if not result["eligible"]:
        final_action = "none"
        override_reason = f"ineligible ({result['reason_code']}); LLM proposal overridden"
    elif result["requires_human_escalation"]:
        final_action = "escalate_to_human_review"
        if recommended != final_action:
            override_reason = "mandatory human escalation; LLM proposal overridden"
    elif recommended not in result["permitted_actions"]:
        final_action = result["permitted_actions"][0] if result["permitted_actions"] else "none"
        override_reason = "proposal outside permitted actions; replaced by safety engine"
    else:
        final_action = recommended

    eligibility_status = "eligible" if result["eligible"] else "ineligible"
    approval_status = "requires_human" if result["requires_human_escalation"] else "auto"
    execution_status = None if result["eligible"] else "skipped_ineligible"
    return {
        "eligibility_status": eligibility_status,
        "stop_reason": result["stop_reason"],
        "requires_human_escalation": result["requires_human_escalation"],
        "permitted_actions": result["permitted_actions"],
        "approval_status": approval_status,
        "recommended_action": final_action,
        "reason_code": result["reason_code"],
        "execution_status": execution_status,
        "audit_log": [
            _audit(
                "validate_safety_node",
                "Deterministic safety engine evaluated the case."
                + (f" Override applied: {override_reason}" if override_reason else ""),
                reason_code=result["reason_code"],
                eligibility_status=eligibility_status,
                approval_status=approval_status,
                permitted_actions=result["permitted_actions"],
            )
        ],
    }


def execute_node(state: RecoveryState) -> dict[str, Any]:
    """Execute the mapped simulated action once under the idempotency guard."""
    transaction_id = state["transaction_id"]
    attempt_count = int(state.get("attempt_count") or 0)
    action = state.get("recommended_action") or "none"
    amount = float(state.get("amount") or 0)

    if state.get("eligibility_status") != "eligible":
        return {
            "execution_status": "skipped_ineligible",
            "idempotency_key": None,
            "final_payment_status": state.get("payment_status") or "failed",
            "simulated_recovered_amount": 0.0,
            "audit_log": [
                _audit(
                    "execute_node",
                    "Skipped: case is ineligible; no side-effect tool ran.",
                    stop_reason=state.get("stop_reason"),
                )
            ],
        }

    if state.get("requires_human_escalation"):
        action = "escalate_to_human_review"

    tool = ACTION_TO_TOOL.get(action)
    if tool is None:
        return {
            "execution_status": "skipped_no_mapped_tool",
            "idempotency_key": None,
            "final_payment_status": state.get("payment_status") or "failed",
            "simulated_recovered_amount": 0.0,
            "audit_log": [
                _audit("execute_node", f"No simulated tool mapped for action {action!r}.")
            ],
        }

    idempotency_key = build_idempotency_key(transaction_id, action, attempt_count)
    try:
        if action == "escalate_to_human_review":
            outcome = escalate_case_action(
                _db(),
                transaction_id=transaction_id,
                attempt_count=attempt_count,
                idempotency_key=idempotency_key,
                trigger_reason=state.get("reason_code") or "policy_escalation",
            )
        else:
            outcome = tool(
                _db(),
                transaction_id=transaction_id,
                attempt_count=attempt_count,
                idempotency_key=idempotency_key,
                amount=amount,
            )
    except DuplicateActionError as exc:
        return {
            "execution_status": "blocked_duplicate",
            "idempotency_key": idempotency_key,
            "final_payment_status": state.get("payment_status") or "failed",
            "simulated_recovered_amount": 0.0,
            "stop_reason": "duplicate_action_blocked",
            "audit_log": [
                _audit(
                    "execute_node",
                    f"Duplicate idempotency key blocked execution: {exc}",
                    idempotency_key=idempotency_key,
                )
            ],
        }

    recovered = float(outcome.get("simulated_recovered_amount") or 0)
    final_status = "recovered" if action in {"retry_payment", "request_payment_method_update"} else (
        state.get("payment_status") or "failed"
    )
    return {
        "execution_status": outcome.get("status") or "executed_simulated",
        "idempotency_key": idempotency_key,
        "final_payment_status": final_status,
        "simulated_recovered_amount": recovered,
        "audit_log": [
            _audit(
                "execute_node",
                f"Simulated action {action!r} executed under idempotency guard.",
                simulated=True,
                idempotency_key=idempotency_key,
                outcome_detail=outcome.get("detail"),
            )
        ],
    }


def record_outcome_node(state: RecoveryState) -> dict[str, Any]:
    """Finalize latency, audit the synthetic-data notice, prepare log payload."""
    started = float(state.get("workflow_started_ms") or 0)
    latency_ms = round((time.time() - started) * 1000.0, 3) if started else 0.0

    payload = {
        "transaction_id": state["transaction_id"],
        "action": state.get("recommended_action") or "none",
        "eligibility_status": state.get("eligibility_status"),
        "approval_status": state.get("approval_status"),
        "stop_reason": (
            state.get("stop_reason")
            if state.get("stop_reason")
            else ("duplicate_action_blocked" if state.get("execution_status") == "blocked_duplicate" else None)
        ),
        "idempotency_key": state.get("idempotency_key"),
        "outcome_status": state.get("execution_status"),
    }

    return {
        "latency_ms": latency_ms,
        "recovery_log_payload": payload,
        "audit_log": [
            _audit(
                "record_outcome_node",
                SYNTHETIC_POLICY_NOTICE,
                recovery_log_payload=payload,
                final_payment_status=state.get("final_payment_status"),
                simulated_recovered_amount=state.get("simulated_recovered_amount", 0.0),
            )
        ],
    }
