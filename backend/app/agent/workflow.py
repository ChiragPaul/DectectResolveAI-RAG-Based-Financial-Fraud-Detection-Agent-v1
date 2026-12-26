"""LangGraph StateGraph wiring for the RecoverAI recovery workflow.

Graph topology (single workflow, no multi-agent split):

    START -> diagnose_node -> retrieve_policy_node -> decide_node
          -> validate_safety_node -+
                (ineligible) -----> record_outcome_node -> END
                (escalate/eligible) -> execute_node -> record_outcome_node -> END

Escalation routing lives inside execute_node, which always selects
escalate_case_action when requires_human_escalation is set; ineligible cases
skip every side-effect tool entirely.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy.orm import Session

from app.agent import nodes
from app.agent.nodes import set_workflow_db
from app.agent.state import RecoveryState

_compiled_workflow = None


def build_recovery_workflow():
    """Compile (and cache) the recovery StateGraph."""
    global _compiled_workflow
    if _compiled_workflow is not None:
        return _compiled_workflow

    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(RecoveryState)
    graph.add_node("diagnose_node", nodes.diagnose_node)
    graph.add_node("retrieve_policy_node", nodes.retrieve_policy_node)
    graph.add_node("decide_node", nodes.decide_node)
    graph.add_node("validate_safety_node", nodes.validate_safety_node)
    graph.add_node("execute_node", nodes.execute_node)
    graph.add_node("record_outcome_node", nodes.record_outcome_node)

    graph.add_edge(START, "diagnose_node")
    graph.add_edge("diagnose_node", "retrieve_policy_node")
    graph.add_edge("retrieve_policy_node", "decide_node")
    graph.add_edge("decide_node", "validate_safety_node")
    graph.add_conditional_edges(
        "validate_safety_node",
        route_after_safety,
        {
            "record_outcome_node": "record_outcome_node",
            "execute_node": "execute_node",
        },
    )
    graph.add_edge("execute_node", "record_outcome_node")
    graph.add_edge("record_outcome_node", END)

    _compiled_workflow = graph.compile()
    return _compiled_workflow


def route_after_safety(state: RecoveryState) -> str:
    """Skip side effects entirely when the safety engine stopped the case."""
    if state.get("eligibility_status") != "eligible":
        return "record_outcome_node"
    return "execute_node"


def run_recovery_workflow(db: Session, transaction_id: str) -> RecoveryState:
    """Run the compiled workflow for one transaction and return final state."""
    set_workflow_db(db)
    workflow = build_recovery_workflow()
    initial_state: RecoveryState = {
        "transaction_id": transaction_id,
        "workflow_started_ms": time.time(),
    }
    final_state = workflow.invoke(initial_state)
    return final_state


def workflow_result_summary(state: RecoveryState) -> dict[str, Any]:
    """Project the final state into the API-facing decision payload."""
    return {
        "transaction_id": state.get("transaction_id"),
        "recommended_action": state.get("recommended_action"),
        "rationale": state.get("rationale"),
        "eligibility_status": state.get("eligibility_status"),
        "stop_reason": state.get("stop_reason"),
        "requires_human_escalation": bool(state.get("requires_human_escalation")),
        "permitted_actions": state.get("permitted_actions", []),
        "approval_status": state.get("approval_status"),
        "idempotency_key": state.get("idempotency_key"),
        "execution_status": state.get("execution_status"),
        "final_payment_status": state.get("final_payment_status"),
        "simulated_recovered_amount": float(state.get("simulated_recovered_amount") or 0),
        "latency_ms": state.get("latency_ms"),
        "policy_citations": state.get("policy_citations", []),
        "audit_log": state.get("audit_log", []),
    }
