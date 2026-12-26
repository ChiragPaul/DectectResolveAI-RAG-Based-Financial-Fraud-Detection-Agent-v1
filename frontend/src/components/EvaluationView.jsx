import React from "react";

const METRIC_ROWS = [
  ["Cohort size", (m) => m.cohort_size],
  ["Eligible failed cases", (m) => m.eligible_failed_cases],
  ["Revenue at risk (simulated ₹)", (m) => Number(m.revenue_at_risk || 0).toLocaleString("en-IN")],
  ["Simulated recovered revenue (₹)", (m) => Number(m.simulated_recovered_revenue || 0).toLocaleString("en-IN")],
  ["Recovery rate", (m) => `${Number(m.recovery_rate || 0).toFixed(1)}%`],
  ["Policy compliance", (m) => `${Number(m.policy_compliance || 0).toFixed(1)}%`],
  ["Invalid intervention rate", (m) => `${Number(m.invalid_intervention_rate || 0).toFixed(1)}%`],
  ["Duplicate action rate", (m) => `${Number(m.duplicate_action_rate || 0).toFixed(1)}%`],
  [
    "Recovery latency (mean / cold-excluded)",
    (m) =>
      `${Number(m.recovery_latency_ms?.mean || 0).toFixed(1)} ms / ${Number(
        m.recovery_latency_ms?.cold_start_excluded_mean || 0
      ).toFixed(1)} ms`,
  ],
  [
    "Stop reason accuracy",
    (m) => (m.stop_reason_accuracy === null || m.stop_reason_accuracy === undefined ? "—" : `${Number(m.stop_reason_accuracy).toFixed(1)}%`),
  ],
];

export default function EvaluationView({ report, error }) {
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
  if (!report) return <div className="card">Loading evaluation report (simulated data)…</div>;

  const cohorts = report.cohorts || [];
  const rag = report.retrieval_metrics;

  return (
    <section className="space-y-6">
      {cohorts.map((block) => (
        <div key={block.dataset_source} className="card">
          <h3 className="text-base font-semibold">
            Cohort: dataset_source ={" "}
            <span className="font-mono text-brand-700">{block.dataset_source}</span>
          </h3>
          <p className="text-xs text-slate-500">
            Synthetic (TXN-*) and Kaggle-derived (KGL-*) cohorts are compared separately and
            never blended.
          </p>
          <table className="mt-3 min-w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2">Metric</th>
                <th className="px-3 py-2">RecoverAI Agent</th>
                <th className="px-3 py-2">Fixed-Retry Baseline</th>
              </tr>
            </thead>
            <tbody>
              {METRIC_ROWS.map(([label, pick]) => (
                <tr key={label} className="border-t border-slate-100">
                  <td className="px-3 py-2">{label}</td>
                  <td className="px-3 py-2 font-medium">{pick(block.agent)}</td>
                  <td className="px-3 py-2">{pick(block.baseline)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}

      <div className="card">
        <h3 className="text-base font-semibold">RAG Retrieval Quality (synthetic policy corpus)</h3>
        {!rag ? (
          <p className="mt-2 text-sm text-slate-500">
            Retrieval metrics not measured in this report run.
          </p>
        ) : (
          <div className="mt-2 grid gap-3 sm:grid-cols-3">
            <div>
              <p className="text-xs uppercase text-slate-500">Hit@1</p>
              <p className="text-xl font-semibold">{Number(rag.hit_at_1 ?? 0).toFixed(3)}</p>
            </div>
            <div>
              <p className="text-xs uppercase text-slate-500">Hit@3</p>
              <p className="text-xl font-semibold">{Number(rag.hit_at_3 ?? 0).toFixed(3)}</p>
            </div>
            <div>
              <p className="text-xs uppercase text-slate-500">MRR</p>
              <p className="text-xl font-semibold">{Number(rag.mrr ?? 0).toFixed(3)}</p>
            </div>
          </div>
        )}
        <p className="mt-3 text-xs text-amber-700">
          Retrieval is scored over SYNTHETIC merchant policies for RecoverAI evaluation —
          not official Razorpay policies.
        </p>
      </div>

      <div className="card">
        <h3 className="text-base font-semibold">Overall Summary</h3>
        <p className="text-sm">
          Agent recovery rate across labeled cohorts:{" "}
          <span className="font-semibold">
            {Number(report.overall?.agent_recovery_rate_across_cohorts ?? 0).toFixed(2)}%
          </span>{" "}
          (simulated).
        </p>
        <p className="text-xs text-amber-700">{report.disclaimer}</p>
      </div>
    </section>
  );
}
