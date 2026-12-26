// Words and formats for the console. Display only: what happens next is decided by the server.

export const STATES = {
  OPENED: "Opened",
  COLLECTING: "Collecting details",
  CONFIRMING: "Waiting for a yes",
  WRITING: "Writing to the TMS",
  DONE: "Done",
  OPTED_OUT: "Opted out",
  CLOSED: "Closed",
  HUMAN: "Handed to the desk",
};

export const STATUS_FILTERS = [
  ["needs_human", "Needs human"],
  ["needs_review", "Needs review"],
  ["taken_over", "Taken over"],
  ...Object.entries(STATES),
];

export const REASONS = {
  CUSTOMER_NOT_REACHABLE: "Not reachable",
  FUTURE_DELIVERY_REQUESTED: "Wants it later",
  ADDRESS_ISSUE: "Address issue",
  COD_NOT_READY: "Cash not ready",
  CUSTOMER_REFUSED: "Refused",
};

export const LANGUAGES = { en: "English", hinglish: "Hinglish", hi: "Hindi", ta: "Tamil" };

export const ACTIONS = {
  reattempt: "Re-attempt",
  address: "New address",
  prepaid: "Switch to prepaid",
  rto: "Return to origin",
  opt_out: "Opt-out",
};

// Why the bot flagged a chat for the desk to read. It carries on meanwhile.
export const REVIEW_REASONS = {
  RUDE: { short: "Rude, but wants the parcel", long: "The customer was rude but still wants the parcel, so the bot carried on." },
  UNSURE: { short: "Gemini was not sure", long: "Gemini could not tell what the customer wants." },
  PROMISE: { short: "Voice agent may have promised", long: "The AI voice agent used promise words, such as refund or discount. Read what it said." },
  REOPENED: { short: "Back after a close", long: "The chat was closed for abuse, and the customer came back asking for a delivery." },
};

export const SENDERS = { customer: "Customer", bot: "Bot", agent: "Desk" };

export const SLOTS = { morning: "Morning", afternoon: "Afternoon", evening: "Evening" };

const EVENTS = {
  STATE_CHANGED: "State changed",
  TMS_WRITE_CONFIRMED: "TMS confirmed",
  TMS_WRITE_REJECTED: "TMS refused",
  TAKEN_OVER: "Taken over by the desk",
  HANDED_BACK: "Handed back to the bot",
  DESK_BOOKING: "Booked by the desk",
  FLAGGED_FOR_REVIEW: "Flagged for review",
  REVIEWED: "Marked reviewed",
  NOT_ALLOWED_FOR_BRAND: "Not allowed for this brand",
  HANDED_OVER: "Handed to the desk by the bot",
  VOICE_CALL_STARTED: "Voice call started",
  VOICE_CALL_ENDED: "Voice call ended",
};

const HANDOVER_REASONS = {
  NO_DAY_WORKS: "The customer is away on every day we can book",
  STUCK: "Two answers in a row the bot could not use",
};

// Tones carry meaning and always come with a word, never colour alone.
const TONES = {
  attention: "bg-amber-100 text-amber-900 ring-amber-300",
  desk: "bg-sky-100 text-sky-900 ring-sky-300",
  good: "bg-emerald-100 text-emerald-900 ring-emerald-300",
  bad: "bg-rose-100 text-rose-900 ring-rose-300",
  ended: "bg-slate-200 text-slate-700 ring-slate-300",
  open: "bg-white text-slate-700 ring-slate-300",
};

export function toneClass(tone) {
  return TONES[tone] || TONES.open;
}

export function conversationStatus(convo) {
  if (convo.opted_out) return { label: STATES.OPTED_OUT, tone: "ended" };
  if (convo.needs_human) return { label: "Needs human", tone: "attention" };
  if (convo.state === "HUMAN") return { label: "Taken over", tone: "desk" };
  if (convo.state === "DONE") return { label: STATES.DONE, tone: "good" };
  if (convo.state === "OPTED_OUT" || convo.state === "CLOSED") return { label: STATES[convo.state], tone: "ended" };
  return { label: STATES[convo.state] || convo.state, tone: "open" };
}

export function writeStatus(status) {
  if (status === "CONFIRMED") return { label: "Confirmed", tone: "good" };
  if (status === "REJECTED") return { label: "Refused", tone: "bad" };
  return { label: "Waiting for the TMS", tone: "attention" };
}

// Times are shown in India time, where the desk works, whatever the device's own zone.
const TIME = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

export function formatTime(iso) {
  return iso ? TIME.format(new Date(iso)) : "";
}

export function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  if (seconds < 1) return "under 1 s";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ${minutes % 60} min`;
  return `${Math.floor(hours / 24)} d ${hours % 24} h`;
}

export function formatInr(value) {
  if (value === null || value === undefined) return "–";
  if (value > 0 && value < 0.01) return "under ₹0.01";
  return `₹${value.toFixed(2)}`;
}

export function writeSummary(write) {
  const payload = write.payload || {};
  if (write.action === "reattempt") return `${payload.date}, ${SLOTS[payload.slot] || payload.slot}`;
  if (write.action === "address") return [payload.line1, payload.landmark, payload.city, payload.pincode].filter(Boolean).join(", ");
  if (write.action === "rto") return payload.reason;
  if (write.action === "prepaid") return "Payment link sent by the TMS";
  return "";
}

export function eventLabel(event) {
  return EVENTS[event.type] || event.type;
}

function actionList(actions) {
  return (actions || []).map((action) => ACTIONS[action] || action).join(", ");
}

// The brand's settings from brand_config, in one line: "Formal · English, Hindi · the bot may book: ...".
export function brandSettings(settings) {
  if (!settings) return null;
  const tone = settings.tone === "formal" ? "Formal" : "Friendly";
  const languages = settings.languages.map((lang) => LANGUAGES[lang] || lang).join(", ");
  return `${tone} · ${languages} · the bot may book: ${actionList(settings.allowed_actions) || "nothing"}`;
}

export function eventDetail(event) {
  const details = event.details || {};
  if (event.type === "STATE_CHANGED") return `${STATES[details.from] || details.from} → ${STATES[details.to] || details.to}`;
  if (event.type === "TAKEN_OVER") return `Was: ${STATES[details.from] || details.from}`;
  if (event.type === "HANDED_BACK") return `Now: ${STATES[details.to] || details.to}`;
  if (event.type === "FLAGGED_FOR_REVIEW") return REVIEW_REASONS[details.reason]?.short || details.reason;
  if (event.type === "NOT_ALLOWED_FOR_BRAND") return `${actionList(details.actions)}: handed to the desk`;
  if (event.type === "VOICE_CALL_STARTED") return details.model;
  if (event.type === "VOICE_CALL_ENDED") return `${details.seconds} seconds`;
  if (event.type === "HANDED_OVER") return HANDOVER_REASONS[details.reason] || details.reason;
  const action = ACTIONS[details.action] || details.action || "";
  if (event.type === "DESK_BOOKING") return `${action}: ${writeStatus(details.status).label.toLowerCase()}`;
  if (details.error) return `${action}: ${details.error}`;
  if (details.found_by === "timeline") return `${action}, found on the shipment after a lost reply`;
  return action;
}
