# RecoverAI — Policy-Aware Agentic Revenue Recovery (Track 03)

RecoverAI is a policy-aware platform that monitors failed payment events,
retrieves the relevant merchant recovery policy via RAG, and executes
policy-compliant recovery workflows through a deterministic safety layer and a
single stateful LangGraph agent — with an auditable decision log and a batch
evaluation harness comparing the agent against a fixed-retry baseline.

> **Honesty notice.** Everything in this repository runs on **synthetic and
> simulated data**. The transaction datasets are synthetic (generated) or
> derived from a public Kaggle e-commerce CSV, the policy corpus consists of
> **synthetic merchant policies** (not official Razorpay policies), and all
> recovery/revenue figures are **simulated sandbox outcomes**. Nothing here is
> real merchant revenue or a real Razorpay decision.

## Contents

- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Backend setup (Windows PowerShell)](#backend-setup-windows-powershell)
- [Data pipelines](#data-pipelines)
- [Running the API](#running-the-api)
- [Recovery workflow and safety rules](#recovery-workflow-and-safety-rules)
- [Evaluation harness](#evaluation-harness)
- [Frontend dashboard](#frontend-dashboard)
- [Tests](#tests)
- [Scope limits (V1)](#scope-limits-v1)

## Architecture

```
Failed payment event
      │
      ▼
FastAPI ingestion (api/) ──► SQLite/PostgreSQL (database/)
      │
      ▼
LangGraph StateGraph (agent/)                       single workflow, no swarm
  diagnose_node → retrieve_policy_node → decide_node
      → validate_safety_node → execute_node → record_outcome_node
      │                 │                │
      │                 │                └── IdempotencyStore (safety/)
      │                 └── Deterministic eligibility engine (safety/)
      ▼
RAG policy retrieval (rag/) — ChromaDB + all-MiniLM-L6-v2
      │
      ▼
Audit trail (RecoveryActionLog) + Evaluation harness (evaluation/)
```

Key invariants:

- The LLM (Gemini, optional) only *proposes* an action and rationale. The
  deterministic safety engine in `app/safety/eligibility.py` validates and can
  override every proposal. Safety rules are never delegated to the LLM.
- Every side effect is simulated and guarded by an idempotency key stored
  **before** execution, so the same transaction/action/attempt never runs twice.
- Ground-truth evaluation labels (`ground_truth_*`) never enter the agent
  state; they are consumed only by the evaluation harness.

## Repository layout

```
AI_agent/
├── AGENTS.md                      # working rules for agents (canonical field names, safety)
├── README.md
├── docs/                          # idea, implementation, tech_stack, safety_rules (+ empty context/milestone)
├── backend/
│   ├── app/
│   │   ├── api/                   # transactions, recovery, evaluation routers (FastAPI)
│   │   ├── database/              # connection, models (Transaction, CustomerHistory,
│   │   │                          #   RecoveryActionLog, IdempotencyRecord)
│   │   ├── rag/                   # ingestion.py (chunk+embed+persist), retrieval.py
│   │   ├── safety/                # eligibility.py (rule engine), idempotency.py (guard)
│   │   ├── agent/                 # state.py, tools.py, nodes.py, workflow.py
│   │   ├── services/              # transaction_service.py, recovery_service.py
│   │   └── main.py                # FastAPI app, CORS, table creation
│   ├── scripts/                   # generate_synthetic_data.py, prepare_kaggle_data.py
│   ├── data/
│   │   ├── policies/              # 6 synthetic merchant policy markdown files
│   │   ├── raw/                   # untouched raw Kaggle download
│   │   ├── synthetic_transactions.csv      # 750 deterministic synthetic rows (TXN-*)
│   │   ├── kaggle_recoverai_transactions.csv  # 2964 adapted rows (KGL-*)
│   │   └── chroma_db/             # persistent ChromaDB policy index
│   ├── evaluation/                # metrics.py, run_evaluation.py, report artifacts
│   └── tests/                     # pytest suites per milestone
└── frontend/                      # React + Vite + Tailwind dashboard
```

## Backend setup (Windows PowerShell)

Requires Python 3.11+.

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Configuration (optional):

- `DATABASE_URL` — defaults to `sqlite:///./recoverai.db` (dev). Models use
  Postgres-compatible SQLAlchemy 2.x types, so pointing this at a PostgreSQL
  DSN is the intended migration path.
- `CHROMA_PERSIST_DIR` — defaults to `backend/data/chroma_db`.
- `GEMINI_API_KEY` — when unset, `decide_node` uses its deterministic offline
  fallback so the whole system runs without network access.
- `RECOVERAI_CORS_ORIGINS` — extra allowed origins for the dashboard.

## Data pipelines

All commands run from `backend/`.

1. **Synthetic dataset (deterministic, seed-fixed):**

   ```powershell
   python scripts/generate_synthetic_data.py
   ```

   Writes exactly 750 labeled rows to `data/synthetic_transactions.csv`,
   covering temporary failures, insufficient funds, invalid payment methods,
   suspected fraud, repeated failures, retry-cap cases, already-recovered
   cases, opted-out customers, and high-value escalation scenarios, each with
   `ground_truth_eligible`, `ground_truth_action`, and
   `ground_truth_stop_reason`.

2. **Kaggle adapter (deterministic, idempotent):**

   ```powershell
   python scripts/prepare_kaggle_data.py
   ```

   Reads the untouched raw download at `data/raw/ecommerce_insights_v2.csv`
   and writes `data/kaggle_recoverai_transactions.csv`. Unsupported payment
   methods (Cash on Delivery) are dropped with logged counts; `User_ID`,
   `Final_Price (Rs.)` (fallback `Price (Rs.)`), `Payment_Method`, and
   `Purchase_Date` are mapped onto RecoverAI fields; Kaggle-only columns are
   preserved inside `metadata_json`. Output IDs are `KGL-*` so they can never
   collide with synthetic `TXN-*` rows.

3. **Policy corpus ingestion (synthetic policies):**

   ```powershell
   python -m app.rag.ingestion
   ```

   Loads the six markdown policies from `data/policies/`, splits them by `##`
   section headings (preserving `source_doc` and `section` metadata), embeds
   chunks locally with `all-MiniLM-L6-v2`, and persists them to ChromaDB.
   Re-running replaces the collection cleanly without duplicating chunks.

4. **Seed the database:**

   ```powershell
   # via the API once the server is running (see below), either source:
   # POST /transactions/seed?source=synthetic
   # POST /transactions/seed?source=kaggle
   ```

   Seeding is idempotent: existing transaction IDs are skipped and
   `CustomerHistory` aggregates are upserted.

## Running the API

```powershell
Set-Location backend
python -m uvicorn app.main:app --reload --port 8000
```

Interactive docs: `http://127.0.0.1:8000/docs`.

Main endpoints (all responses carry simulated-data labels):

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness probe |
| GET | `/transactions` | List/filter/paginate transactions (`source`, `payment_status`, `failure_category`, `limit`, `offset`) |
| GET | `/transactions/{transaction_id}` | Single transaction (404 when absent) |
| POST | `/transactions/seed?source=synthetic\|kaggle` | Idempotent CSV seeding |
| POST | `/recovery/run/{transaction_id}` | Run the recovery workflow (409 when the idempotency key already executed) |
| GET | `/recovery/audit/{transaction_id}` | Latest decision + chronological audit log |
| GET | `/evaluation/report` | Serve `evaluation/evaluation_report.json` |
| GET | `/evaluation/summary` | Serve `evaluation/evaluation_summary.csv` as CSV |

## Recovery workflow and safety rules

Node order (single LangGraph workflow):

```
diagnose_node → retrieve_policy_node → decide_node
→ validate_safety_node → execute_node → record_outcome_node
```

Hard stops enforced in Python (`app/safety/eligibility.py`), which the LLM may
explain but never override:

1. `payment_status == "recovered"` → stop immediately (`already_paid`).
2. `attempt_count >= 3` → stop retrying (`retry_limit_exceeded`).
3. `customer_opted_out == True` → block all notification actions; if nothing
   else is permitted, stop (`customer_opted_out`).
4. Duplicate idempotency key for the same transaction/action/attempt → block
   (`duplicate_action_blocked`). Keys are built as
   `{transaction_id}:{action}:{attempt_count + 1}` and stored before any
   simulated action executes.

Mandatory human escalation:

- `failure_category == "suspected_fraud"`.
- `amount >= 50000` INR combined with `repeated_failure`.

Canonical model field names (kept consistent across API payloads, agent state,
and evaluation code): `transaction_id`, `payment_status`, `failure_category`,
`amount`, `customer_opted_out`, `attempt_count`, `eligibility_status`,
`approval_status`, `action`, `stop_reason`, plus the idempotency key above.

## Evaluation harness

```powershell
Set-Location backend
python -m evaluation.run_evaluation --source both --limit 20 --warmup-rag
```

Flags: `--source synthetic|kaggle|both`, `--limit` (per source), `--seed`
(reproducible sampling), `--warmup-rag` (pre-load embeddings so cold start does
not distort latency), `--reset-eval-state` (clean, isolated eval database).

Behavior:

- Cohorts are strictly separated by dataset source (`TXN-*` vs `KGL-*`);
  synthetic and Kaggle rows are never blended silently.
- `ground_truth_*` columns are stripped before either strategy runs; they are
  used only afterward for `stop_reason_accuracy`.
- The **fixed-retry baseline** retries every failed payment once, deliberately
  ignoring opt-outs, retry caps, fraud escalation, and idempotency guards.
- The **RecoverAI agent** runs through the same service/workflow layer used in
  production paths, inside an isolated evaluation database.
- Outputs: `evaluation/evaluation_report.json` and
  `evaluation/evaluation_summary.csv`, both stamped with simulated-data
  disclaimers and synthetic-policy notices.

Metrics per cohort and strategy: revenue at risk, simulated recovered revenue,
recovery rate, policy compliance, duplicate action rate, invalid intervention
rate, recovery latency (mean/p50/p95 plus cold-start-excluded mean), stop
reason accuracy, and RAG retrieval Hit@1 / Hit@3 / MRR.

## Frontend dashboard

Requires Node.js 18+.

```powershell
Set-Location frontend
npm install
npm run dev      # http://localhost:5173 (Vite dev server)
npm run build    # production build into frontend/dist
```

Set `VITE_API_BASE_URL` (default `http://127.0.0.1:8000`) via `.env` — see
`.env.example`. The backend already allows the Vite dev-server origins in CORS.

Views:

- A persistent banner labeling every metric and amount as simulated/sandbox
  data with synthetic-policy attribution.
- **KPI Cards** — revenue at risk, simulated recovered revenue, recovery rate,
  policy compliance, invalid intervention rate, duplicate action rate, with an
  agent-vs-baseline split and a synthetic/Kaggle cohort switch (sources are
  never blended).
- **Transactions** — filter by dataset source, payment status, and failure
  category; paginate; run recovery per row (200 executed / 409 duplicate /
  404 missing handled explicitly); open the case inspection drawer.
- **Case Inspection Drawer** — latest decision (action, eligibility, approval,
  stop reason, idempotency key, outcome), retrieved policy citations
  (source_doc + section + synthetic notice), and the chronological audit log.
- **Evaluation Comparison** — cohort-separated agent-vs-baseline metric tables
  plus RAG Hit@1/Hit@3/MRR.

## Tests

```powershell
Set-Location backend
python -m pytest tests -q
```

Suites included:

- `tests/test_kaggle_adapter.py` — column mapping, ID disjointness,
  determinism, safety-aligned edge cases, idempotent seeding with customer
  history upserts.
- `tests/test_rag_retrieval.py` — golden query-to-policy pairs; asserts
  Hit@3 ≥ 0.80 and prints per-query Hit@1/Hit@3 summaries.
- `tests/test_safety.py` — hard stops, mandatory escalations, permitted-action
  filtering, idempotency duplicate blocking.
- `tests/test_recovery_workflow.py` — eligible execution, all stop reasons,
  fraud escalation, duplicate-run 409 behavior, audit persistence.
- `tests/test_evaluation.py` — metric math (zero division, invalid
  interventions), cohort separation, ground-truth stripping, end-to-end
  report generation.

## Scope limits (V1)

In scope: payment-failure recovery only — structured transaction data,
synthetic failures, optional Razorpay Test Mode sandbox adapter.

Out of scope: checkout abandonment, overdue B2B invoices, recurring-mandate
recovery, microservices, multi-agent swarms, and any claim that simulated or
Test Mode outcomes represent real merchant revenue.
