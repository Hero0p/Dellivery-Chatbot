// The list: metrics on top, then filters, then conversations with "needs human" first.
// Filters live in the address bar, so a reload or the back button keeps them.
import { api, usePolling } from "../api.js";
import { Link, navigate } from "../router.js";
import { LANGUAGES, REASONS, SENDERS, STATUS_FILTERS, conversationStatus, formatTime } from "./labels.js";
import Metrics from "./Metrics.jsx";
import { Badge, FIELD, Notice, SECONDARY } from "./ui.jsx";

const FILTERS = [
  { name: "status", label: "Status", options: () => STATUS_FILTERS },
  { name: "reason", label: "Reason", options: (o) => o.reason.map((value) => [value, REASONS[value] || value]) },
  { name: "brand", label: "Brand", options: (o) => o.brand.map((value) => [value, value]) },
  { name: "city", label: "City", options: (o) => o.city.map((value) => [value, value]) },
  { name: "language", label: "Language", options: (o) => o.language.map((value) => [value, LANGUAGES[value] || value]) },
];

export default function ConversationList({ search }) {
  const params = new URLSearchParams(search);
  const query = params.toString();
  const list = usePolling(() => api(`/api/ops/conversations${query ? `?${query}` : ""}`), query);
  const metrics = usePolling(() => api("/api/ops/metrics"), "metrics");

  function setFilter(name, value) {
    const next = new URLSearchParams(search);
    if (value) next.set(name, value);
    else next.delete(name);
    const text = next.toString();
    navigate(`/ops${text ? `?${text}` : ""}`, { replace: true });
  }

  const options = list.data?.options || { reason: [], brand: [], city: [], language: [] };
  const rows = list.data?.conversations || [];
  const filtered = FILTERS.some((filter) => params.get(filter.name));

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Conversations</h1>

      <Metrics metrics={metrics.data} />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {FILTERS.map((filter) => (
          <label key={filter.name} className="space-y-1">
            <span className="text-xs font-medium text-slate-600">{filter.label}</span>
            <select value={params.get(filter.name) || ""} onChange={(event) => setFilter(filter.name, event.target.value)} className={FIELD}>
              <option value="">Any</option>
              {filter.options(options).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        ))}
        <div className="flex items-end">
          <button
            type="button"
            disabled={!filtered}
            onClick={() => navigate("/ops", { replace: true })}
            className={`${SECONDARY} w-full`}
          >
            Clear filters
          </button>
        </div>
      </div>

      {list.error && <Notice tone="error">Could not load the list: {list.error.message} Trying again…</Notice>}

      <section className="overflow-hidden rounded-xl bg-white ring-1 ring-slate-200">
        <div className="border-b border-slate-100 px-4 py-2 text-xs text-slate-500">
          {list.data ? `${list.data.total.toLocaleString("en-IN")} conversations${list.data.total > rows.length ? `, showing the first ${rows.length}` : ""}` : "Loading…"}
        </div>
        {list.data && rows.length === 0 && <p className="px-4 py-8 text-center text-sm text-slate-500">No conversations match.</p>}
        <ul className="divide-y divide-slate-100">
          {rows.map((row) => (
            <ConversationRow key={row.id} row={row} />
          ))}
        </ul>
      </section>
    </div>
  );
}

function ConversationRow({ row }) {
  const status = conversationStatus(row);
  return (
    <li>
      <Link
        to={`/ops/c/${row.id}`}
        className={`block px-4 py-3 hover:bg-slate-50 focus-visible:bg-slate-50 focus-visible:outline-none ${row.needs_human ? "border-l-4 border-amber-400" : "border-l-4 border-transparent"}`}
      >
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="font-medium text-slate-900">{row.awb}</span>
          <span className="text-sm text-slate-500">{row.brand}</span>
          <Badge {...status} />
          {!row.proactive && <Badge label="Eval" tone="ended" />}
          <span className="ml-auto text-xs text-slate-500">{formatTime(row.last_activity)}</span>
        </div>
        <div className="mt-1 flex flex-wrap gap-x-3 text-sm text-slate-600">
          <span>{REASONS[row.reason] || row.reason}</span>
          {row.city && <span>{row.city}</span>}
          <span>{LANGUAGES[row.language] || "Language not known yet"}</span>
        </div>
        {row.last_text && (
          <p className="mt-1 truncate text-sm text-slate-500">
            <span className="text-slate-400">{SENDERS[row.last_sender]}:</span> {row.last_text}
          </p>
        )}
      </Link>
    </li>
  );
}
