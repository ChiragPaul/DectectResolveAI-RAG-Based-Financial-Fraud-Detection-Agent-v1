import React, { useState } from "react";

const SOURCES = ["synthetic", "kaggle"];

function formatCurrency(value) {
  const numeric = Number(value || 0);
  return `₹${numeric.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

function formatRate(value) {
  return value === null || value === undefined ? "—" : `${Number(value).toFixed(1)}%`;
}

function Kpi({ label, agentValue, baselineValue, hint }) {
  return (
    <div className="card">
      <p className="text-xs uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 text-xl font-semibold text-slate-900">{agentValue}</p>
      <p className="mt-1 text-xs text-slate-600">
        Fixed-retry baseline: <span className="font-medium">{baselineValue}</span>
      </p>
      {hint ? <p className="mt-1 text-[11px] text-slate-400">{hint}</p> : null}
    </div>
  );
}

export default function KpiCards({ report, error }) {
  const [source, setSource] = useState("synthetic");

  if (error) {
    return (
      <div className="card border-amber-300 bg-amber-50 text-amber-900">
        <p className="font-semibold">Evaluation report unavailable</p>
        <p className="text-sm">{error}</p>
        <p className="text-xs mt-1">
          Generate it with <code>python -m evaluation.run_evaluation --source both</code>{" "}
          from <code>backend/</code>.
        </p>
      </div>
    );
  }
  if (!report) {
    return <div className="card">Loading evaluation report (simulated data)…</div>;
  }

  const cohort = (report.cohorts || []).find((block) => block.dataset_source === source);

  const agent = cohort ? cohort.agent : null;
  const baseline = cohort ? cohort.baseline : null;

  return (
    <section>
      <div className="mb-4 flex items-center gap-2">
        <span className="text-sm font-medium text-slate-700">Cohort:</span>
        {SOURCES.map((entry) => (
          <button
            key={entry}
            onClick={() => setSource(entry)}
            className={source === entry ? "btn" : "btn-secondary"}
          >
            {entry === "synthetic" ? "Synthetic (TXN-*)" : "Kaggle-derived (KGL-*)"}
          </button>
        ))}
        <span className="text-xs text-slate-500">
          Cohorts are always shown separately; sources are never blended.
        </span>
      </div>

      {!cohort ? (
        <div className="card">No cohort block labeled “{source}” exists in this report.</div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Kpi
            label="Revenue at Risk (simulated INR)"
            agentValue={formatCurrency(agent?.revenue_at_risk)}
            baselineValue={formatCurrency(baseline?.revenue_at_risk)}
            hint="Sum of eligible failed payment amounts in this labeled cohort."
          />
          <Kpi
            label="Simulated Recovered Revenue"
            agentValue={formatCurrency(agent?.simulated_recovered_revenue)}
            baselineValue={formatCurrency(baseline?.simulated_recovered_revenue)}
            hint="Sandbox execution outcomes only; never real merchant revenue."
          />
          <Kpi
            label="Recovery Rate"
            agentValue={formatRate(agent?.recovery_rate)}
            baselineValue={formatRate(baseline?.recovery_rate)}
            hint="Recovered eligible cases / eligible failed cases."
          />
          <Kpi
            label="Policy Compliance"
            agentValue={formatRate(agent?.policy_compliance)}
            baselineValue={formatRate(baseline?.policy_compliance)}
            hint="Actions and escalations matching deterministic safety rules."
          />
          <Kpi
            label="Invalid Intervention Rate"
            agentValue={formatRate(agent?.invalid_intervention_rate)}
            baselineValue={formatRate(baseline?.invalid_intervention_rate)}
            hint="Side-effect executions on ineligible cases."
          />
          <Kpi
            label="Duplicate Action Rate"
            agentValue={formatRate(agent?.duplicate_action_rate)}
            baselineValue={formatRate(baseline?.duplicate_action_rate)}
            hint="Runs blocked by the idempotency key guard."
          />
        </div>
      )}
    </section>
  );
}
