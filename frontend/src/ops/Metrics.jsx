// The five numbers from docs/plan.md, worked out by the server. A rescue is labelled "booked":
// the sandbox cannot show whether the parcel was then delivered.
import { formatDuration, formatInr } from "./labels.js";

export default function Metrics({ metrics }) {
  const m = metrics || {};
  const count = (value) => (value === undefined ? "–" : value.toLocaleString("en-IN"));
  const tiles = [
    { label: "Contacted", value: count(m.contacted), note: "Conversations with a message sent" },
    { label: "Resolved", value: count(m.resolved), note: "Re-attempt, return or opt-out saved" },
    {
      label: "Booked",
      value: m.booked_pct === null || m.booked_pct === undefined ? "–" : `${m.booked_pct}%`,
      note: m.contacted === undefined ? "Re-attempt confirmed in the TMS" : `${m.booked} of ${m.contacted} contacted, confirmed in the TMS`,
    },
    { label: "Median time to resolve", value: formatDuration(m.median_resolve_seconds), note: "First message to TMS confirmation" },
    {
      label: "Cost per booking",
      value: formatInr(m.cost_per_booking_inr),
      note: m.inr_per_usd ? `LLM cost, at ₹${m.inr_per_usd} to $1` : "LLM cost",
      wide: true,
    },
  ];
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
      {tiles.map((tile) => (
        <div key={tile.label} className={`rounded-xl bg-white p-4 ring-1 ring-slate-200 ${tile.wide ? "col-span-2 sm:col-span-1" : ""}`}>
          <dt className="text-sm text-slate-600">{tile.label}</dt>
          <dd className="mt-1 text-2xl font-semibold text-slate-900">{tile.value}</dd>
          <dd className="mt-1 text-xs text-slate-500">{tile.note}</dd>
        </div>
      ))}
    </dl>
  );
}
