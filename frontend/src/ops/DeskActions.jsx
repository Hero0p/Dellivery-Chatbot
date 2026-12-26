// Take over, reply, book and hand back. The server decides what is allowed and checks every
// booking; this only shows the controls it says apply, and asks the desk to confirm a booking.
import { useState } from "react";
import { api } from "../api.js";
import { ACTIONS, REVIEW_REASONS, SLOTS } from "./labels.js";
import { FIELD, Notice, PRIMARY, Panel, SECONDARY } from "./ui.jsx";

export default function DeskActions({ convo, onChange }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);

  // Every action goes to the server, and the page reloads the conversation afterwards.
  async function send(action, body) {
    setBusy(true);
    setProblem(null);
    try {
      return await api(`/api/ops/conversations/${convo.id}/${action}`, { method: "POST", body });
    } catch (error) {
      setProblem(error.message);
      return null;
    } finally {
      setBusy(false);
      onChange();
    }
  }

  if (convo.opted_out) {
    return (
      <Panel title="Desk">
        <Notice>The customer opted out, on this order or another. Nothing more can be sent or booked.</Notice>
      </Panel>
    );
  }

  if (!convo.taken_over) {
    return (
      <Panel title={convo.needs_human ? "This chat needs a person" : "The bot has this chat"}>
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" disabled={busy || !convo.can_take_over} onClick={() => send("takeover")} className={PRIMARY}>
            Take over
          </button>
          <p className="text-sm text-slate-600">The bot stops replying until you hand the chat back. A STOP from the customer still works.</p>
        </div>
        {problem && <div className="mt-3"><Notice tone="error">{problem}</Notice></div>}
      </Panel>
    );
  }

  return (
    <Panel
      title="You have this chat"
      action={
        <button type="button" disabled={busy || convo.write_pending} onClick={() => send("handback")} className={SECONDARY}>
          Hand back to the bot
        </button>
      }
    >
      <div className="space-y-5">
        <p className="text-sm text-slate-600">
          The bot is silent. When you hand back, it starts again from what the TMS has confirmed and says nothing until the customer writes.
        </p>
        {convo.write_pending && <Notice tone="warn">A write is waiting for the TMS. The background job retries it with its saved key. Booking and hand back wait until it is settled.</Notice>}
        {problem && <Notice tone="error">{problem}</Notice>}
        <Reply busy={busy} send={send} />
        <Booking convo={convo} busy={busy} send={send} />
      </div>
    </Panel>
  );
}

// A chat the bot flagged for the desk to read. The bot carries on; this only says why, and lets the
// desk clear the flag once it has read the chat.
export function ReviewFlag({ convo, onChange }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  if (!convo.needs_review) return null;

  async function markReviewed() {
    setBusy(true);
    setProblem(null);
    try {
      await api(`/api/ops/conversations/${convo.id}/reviewed`, { method: "POST" });
    } catch (error) {
      setProblem(error.message);
    } finally {
      setBusy(false);
      onChange();
    }
  }

  return (
    <Panel
      title="Flagged for review"
      action={
        <button type="button" disabled={busy} onClick={markReviewed} className={SECONDARY}>
          Mark reviewed
        </button>
      }
    >
      <div className="space-y-3">
        <Notice tone="warn">{REVIEW_REASONS[convo.review_reason]?.long || "The bot asked for a person to read this chat."} The bot is still replying. Take over if a person should answer.</Notice>
        {problem && <Notice tone="error">{problem}</Notice>}
      </div>
    </Panel>
  );
}

function Reply({ busy, send }) {
  const [text, setText] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (await send("messages", { text })) setText("");
  }

  return (
    <form onSubmit={submit} className="space-y-2">
      <label className="block space-y-1">
        <span className="text-sm font-medium text-slate-700">Reply to the customer</span>
        <textarea rows={3} maxLength={1000} value={text} onChange={(event) => setText(event.target.value)} className={FIELD} />
      </label>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-slate-500">No refunds, discounts, free delivery or percentages: the server refuses them.</p>
        <button type="submit" disabled={busy || !text.trim()} className={PRIMARY}>
          Send
        </button>
      </div>
    </form>
  );
}

function Booking({ convo, busy, send }) {
  const [chosen, setChosen] = useState(convo.can_book[0] || "reattempt");
  const [day, setDay] = useState("");
  const [slot, setSlot] = useState("");
  const [line1, setLine1] = useState("");
  const [landmark, setLandmark] = useState("");
  const [pincode, setPincode] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [result, setResult] = useState(null);

  if (convo.can_book.length === 0) {
    return <Notice>Nothing more can be booked: the return to origin is confirmed.</Notice>;
  }
  const action = convo.can_book.includes(chosen) ? chosen : convo.can_book[0];
  const chosenDay = convo.days.find((option) => option.date === day);
  const slots = chosenDay ? chosenDay.slots : [];
  const ready = action === "reattempt" ? chosenDay && slots.includes(slot) : action === "address" ? line1.trim() && pincode.trim() : true;
  const body =
    action === "reattempt" ? { action, date: day, slot } : action === "address" ? { action, line1, landmark, pincode } : { action };

  const question = {
    reattempt: chosenDay && `Book a re-attempt for ${chosenDay.label}, ${(SLOTS[slot] || "").toLowerCase()}?`,
    address: `Change the address to ${[line1.trim(), landmark.trim(), pincode.trim()].filter(Boolean).join(", ")}? This books no re-attempt by itself.`,
    prepaid: "Switch this order to prepaid? The TMS sends the customer a payment link. This books no re-attempt by itself.",
    rto: "Return this parcel to the brand? This is final: nothing more can be booked after it.",
  }[action];

  async function book() {
    setResult(await send("book", body));
    setConfirming(false);
  }

  function choose(next) {
    setChosen(next);
    setConfirming(false);
    setResult(null);
  }

  return (
    <div className="space-y-3 border-t border-slate-100 pt-4">
      <h3 className="text-sm font-medium text-slate-700">Book an outcome in the TMS</h3>
      <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="What to book">
        {convo.can_book.map((option) => (
          <button
            key={option}
            type="button"
            role="radio"
            aria-checked={action === option}
            onClick={() => choose(option)}
            className={action === option ? PRIMARY : SECONDARY}
          >
            {ACTIONS[option]}
          </button>
        ))}
      </div>

      {action === "reattempt" && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Day</span>
            <select value={day} onChange={(event) => { setDay(event.target.value); setSlot(""); setConfirming(false); }} className={FIELD}>
              <option value="">Choose a day</option>
              {convo.days.map((option) => (
                <option key={option.date} value={option.date}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Slot</span>
            <select value={slot} disabled={!chosenDay} onChange={(event) => { setSlot(event.target.value); setConfirming(false); }} className={FIELD}>
              <option value="">Choose a slot</option>
              {slots.map((option) => (
                <option key={option} value={option}>
                  {SLOTS[option]}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}

      {action === "address" && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 sm:col-span-2">
            <span className="text-xs font-medium text-slate-600">House and street</span>
            <input value={line1} maxLength={200} onChange={(event) => { setLine1(event.target.value); setConfirming(false); }} className={FIELD} />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Landmark (optional)</span>
            <input value={landmark} maxLength={200} onChange={(event) => { setLandmark(event.target.value); setConfirming(false); }} className={FIELD} />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Pincode</span>
            <input
              value={pincode}
              inputMode="numeric"
              maxLength={6}
              onChange={(event) => { setPincode(event.target.value); setConfirming(false); }}
              className={FIELD}
            />
          </label>
        </div>
      )}

      {!confirming && (
        <button type="button" disabled={busy || !ready || convo.write_pending} onClick={() => { setConfirming(true); setResult(null); }} className={PRIMARY}>
          Book…
        </button>
      )}
      {confirming && (
        <div className="space-y-3 rounded-lg bg-slate-50 p-3 ring-1 ring-inset ring-slate-200">
          <p className="text-sm text-slate-900">{question}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={book} className={PRIMARY}>
              {busy ? "Booking…" : "Yes, book it"}
            </button>
            <button type="button" disabled={busy} onClick={() => setConfirming(false)} className={SECONDARY}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {result && <Notice tone={result.status === "CONFIRMED" ? "good" : result.status === "PENDING" ? "warn" : "error"}>{result.message}</Notice>}
    </div>
  );
}
