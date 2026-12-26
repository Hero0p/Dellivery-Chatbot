// One conversation: the chat and the desk's controls, then the shipment, TMS writes and timeline.
import { useEffect, useRef } from "react";
import { api, usePolling } from "../api.js";
import { Link } from "../router.js";
import DeskActions, { ReviewFlag } from "./DeskActions.jsx";
import {
  ACTIONS,
  LANGUAGES,
  REASONS,
  SENDERS,
  SLOTS,
  brandSettings,
  conversationStatus,
  eventDetail,
  eventLabel,
  formatTime,
  writeStatus,
  writeSummary,
} from "./labels.js";
import { Badge, Notice, Panel, SECONDARY } from "./ui.jsx";

export default function ConversationView({ id }) {
  const { data, error, refresh } = usePolling(() => api(`/api/ops/conversations/${id}`), String(id));

  if (error?.status === 404) {
    return (
      <div className="space-y-3">
        <BackLink />
        <Notice tone="error">No such conversation.</Notice>
      </div>
    );
  }
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  return (
    <div className="space-y-4">
      <BackLink />
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">{data.awb}</h1>
        <Badge {...conversationStatus(data)} />
        {data.needs_review && <Badge label="Review" tone="attention" />}
        {!data.proactive && <Badge label="Test" tone="ended" />}
        <span className="text-sm text-slate-600">
          {data.brand} · {REASONS[data.reason] || data.reason} · {LANGUAGES[data.language] || "Language not known yet"}
        </span>
        <a href={data.chat_path} target="_blank" rel="noreferrer" className={`${SECONDARY} ml-auto`}>
          Open the customer&rsquo;s chat ↗
        </a>
      </div>
      {error && <Notice tone="warn">Could not refresh: {error.message} Trying again…</Notice>}

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="space-y-4">
          <Chat messages={data.messages} />
          <ReviewFlag convo={data} onChange={refresh} />
          <DeskActions convo={data} onChange={refresh} />
        </div>
        <div className="space-y-4">
          <Shipment convo={data} />
          <Writes writes={data.writes} />
          <Timeline events={data.timeline} />
        </div>
      </div>
    </div>
  );
}

function BackLink() {
  return (
    <Link to="/ops" className="text-sm text-slate-600 hover:text-slate-900">
      ← All conversations
    </Link>
  );
}

function Chat({ messages }) {
  const box = useRef(null);
  // Follow new messages, unless the desk has scrolled up to read. Noted on scroll, before new
  // messages make the box taller, so a poll that brings several at once still follows them.
  const following = useRef(true);
  const count = messages.length;
  useEffect(() => {
    if (following.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [count]);

  function noteScroll(event) {
    const el = event.currentTarget;
    following.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  }

  return (
    <Panel title="Chat">
      <div ref={box} onScroll={noteScroll} className="-m-4 max-h-[60vh] space-y-3 overflow-y-auto p-4">
        {messages.length === 0 && <p className="text-sm text-slate-500">No messages yet.</p>}
        {messages.map((message) => (
          <Message key={message.id} message={message} />
        ))}
      </div>
    </Panel>
  );
}

function Message({ message }) {
  const fromCustomer = message.sender === "customer";
  const style = fromCustomer ? "bg-slate-100 text-slate-900" : message.sender === "agent" ? "bg-sky-50 text-slate-900 ring-1 ring-sky-200" : "bg-white text-slate-900 ring-1 ring-slate-200";
  return (
    <div className={`flex ${fromCustomer ? "justify-start" : "justify-end"}`}>
      <div className={`max-w-[85%] rounded-2xl px-3 py-2 ${style}`}>
        <p className="whitespace-pre-line break-words text-sm">{message.text}</p>
        <p className="mt-1 text-right text-[11px] text-slate-500">
          {SENDERS[message.sender]} · {formatTime(message.sent_at)}
        </p>
      </div>
    </div>
  );
}

function Shipment({ convo }) {
  const raw = convo.raw || {};
  const customer = raw.customer || {};
  const address = raw.address || {};
  const rows = [
    ["Customer", customer.name],
    ["Phone", customer.phone && <a href={`tel:${customer.phone}`} className="underline decoration-slate-300 underline-offset-2">{customer.phone}</a>],
    ["Address on the NDR", [address.line1, address.landmark, address.city, address.pincode].filter(Boolean).join(", ")],
    ["Payment", [raw.payment_mode, raw.cod_amount ? `₹${raw.cod_amount}` : null].filter(Boolean).join(", ")],
    ["Failed attempt", raw.attempted_at && `Attempt ${raw.attempt_no ?? "?"}, ${formatTime(raw.attempted_at)}`],
    ["Courier's note", raw.courier_remark],
    ["Language hint", LANGUAGES[customer.preferred_language] || customer.preferred_language],
    ["Items", (raw.items || []).map((item) => `${item.name} × ${item.qty}`).join(", ")],
    ["Brand settings", brandSettings(convo.brand_settings)],
    ["LLM", convo.llm.calls ? `${convo.llm.calls} calls, $${Number(convo.llm.cost_usd).toFixed(4)}` : "No calls"],
  ].filter(([, value]) => value);

  return (
    <Panel title="Shipment">
      <dl className="grid grid-cols-[8.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-slate-500">{label}</dt>
            <dd className="break-words text-slate-900">{value}</dd>
          </div>
        ))}
      </dl>
      {convo.draft.length > 0 && (
        <div className="mt-4 border-t border-slate-100 pt-3">
          <h3 className="text-xs font-medium text-slate-600">Agreed with the bot, not written yet</h3>
          <ul className="mt-1 space-y-1 text-sm text-slate-900">
            {convo.draft.map((outcome) => (
              <li key={outcome.action}>{draftLine(outcome)}</li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function draftLine(outcome) {
  const name = ACTIONS[outcome.action] || outcome.action;
  if (outcome.action === "reattempt") return `${name}: ${outcome.date || "day not given"}, ${SLOTS[outcome.slot] || "slot not given"}`;
  if (outcome.action === "address") return `${name}: ${[outcome.line1, outcome.landmark, outcome.pincode].filter(Boolean).join(", ") || "not given yet"}`;
  return name;
}

function Writes({ writes }) {
  return (
    <Panel title="TMS writes">
      {writes.length === 0 && <p className="text-sm text-slate-500">Nothing written to the TMS yet.</p>}
      <ul className="space-y-3">
        {writes.map((write) => (
          <li key={write.id} className="text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-slate-900">{ACTIONS[write.action] || write.action}</span>
              <Badge {...writeStatus(write.status)} />
              <span className="ml-auto text-xs text-slate-500">{formatTime(write.updated_at)}</span>
            </div>
            <p className="mt-0.5 break-words text-slate-600">{writeSummary(write)}</p>
            {(write.tries > 1 || write.last_error) && (
              <p className="text-xs text-slate-500">
                {write.tries} tries{write.last_error ? `, last error ${write.last_error}` : ""}
              </p>
            )}
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Timeline({ events }) {
  return (
    <Panel title="Timeline">
      {events.length === 0 && <p className="text-sm text-slate-500">Nothing yet.</p>}
      <ol className="space-y-2">
        {events.map((event, index) => (
          <li key={index} className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 text-sm">
            <span className="text-xs leading-5 text-slate-500">{formatTime(event.at)}</span>
            <span>
              <span className="text-slate-900">{eventLabel(event)}</span>
              <span className="block break-words text-slate-600">{eventDetail(event)}</span>
            </span>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
