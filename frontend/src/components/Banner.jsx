import React from "react";

export default function Banner() {
  return (
    <div className="bg-amber-100 border-y border-amber-300 text-amber-900">
      <div className="mx-auto max-w-7xl px-4 py-2 text-center text-sm font-semibold">
        SIMULATED / SANDBOX DATA — every metric, recovery amount, and outcome shown in
        this dashboard is a simulated evaluation result over synthetic datasets and is
        NOT real merchant revenue. Policy grounding uses SYNTHETIC merchant policies,
        not official Razorpay policies.
      </div>
    </div>
  );
}
