// The customer's chat at /chat/:token. Display only: the server picks every reply and every button,
// and a button sends its label as an ordinary message.
import { useEffect, useRef, useState } from "react";
import { api, usePolling } from "../api.js";
import Call from "./Call.jsx";

// The customer's own clock: they are in India, and it matches their phone.
const TIME = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

export default function Chat({ token }) {
  const path = `/api/chat/${encodeURIComponent(token)}`;
  const { data, error, show } = usePolling(() => api(path), token);
  const [sending, setSending] = useState(null); // { text, count } while the bot works on a message
  const [typed, setTyped] = useState("");
  const [notSent, setNotSent] = useState(false);
  const calling = useRef(null); // the voice call, while there is one

  async function send(text, fromBox) {
    text = text.trim();
    if (!text || sending) return;
    setSending({ text, count: data.messages.length });
    setNotSent(false);
    if (fromBox) setTyped("");
    try {
      const fresh = await api(`${path}/messages`, { method: "POST", body: { text } });
      show(fresh);
      const last = fresh.messages.at(-1);
      if (last?.sender === "bot") calling.current?.tell(last.text);
    } catch {
      setNotSent(true);
      if (fromBox) setTyped(text);
    } finally {
      setSending(null);
    }
  }

  if (!data) {
    return (
      <main className="flex h-dvh items-center justify-center bg-slate-100 p-6 text-center text-slate-600">
        {error ? (error.status === 404 ? "This chat link is not valid." : "Cannot reach Dellivery. Check your connection.") : "Loading…"}
      </main>
    );
  }

  const { labels } = data;
  // The message being sent, until the server's copy of it arrives.
  const pending = sending && data.messages.length === sending.count ? sending.text : null;
  return (
    <div className="flex h-dvh justify-center bg-slate-200">
      <div lang={LANG_TAGS[data.language]} className="flex w-full max-w-2xl flex-col bg-slate-100 sm:shadow-xl">
        <header className="flex items-center gap-3 bg-indigo-700 px-4 py-3 text-white">
          <span aria-hidden="true" className="flex size-10 items-center justify-center rounded-full bg-white text-lg font-bold text-indigo-700">
            D
          </span>
          <div>
            <h1 className="font-semibold leading-tight">Dellivery</h1>
            <p className="text-sm leading-tight text-indigo-100">{data.brand}</p>
          </div>
        </header>

        <Messages messages={data.messages} pending={pending} typing={Boolean(sending)} team={labels.chat_team} />

        <footer className="space-y-2 border-t border-slate-200 bg-white p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          {notSent && (
            <p role="alert" className="text-sm text-rose-700">
              {labels.chat_not_sent}
            </p>
          )}
          <Call path={path} labels={labels} offered={data.voice} calling={calling} />
          {!sending && data.quick_replies.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {data.quick_replies.map((reply) => (
                <button
                  key={reply}
                  type="button"
                  onClick={() => send(reply, false)}
                  className="rounded-full bg-white px-4 py-2 text-[15px] font-medium text-indigo-700 ring-1 ring-inset ring-indigo-300 hover:bg-indigo-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-700"
                >
                  {reply}
                </button>
              ))}
            </div>
          )}
          <form
            className="flex items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              send(typed, true);
            }}
          >
            <input
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              maxLength={2000}
              enterKeyHint="send"
              aria-label={labels.chat_placeholder}
              placeholder={labels.chat_placeholder}
              className="min-w-0 flex-1 rounded-full border-0 bg-slate-100 px-4 py-2.5 text-[16px] leading-relaxed text-slate-900 ring-1 ring-inset ring-slate-200 placeholder:text-slate-500 focus:ring-2 focus:ring-indigo-600"
            />
            <button
              type="submit"
              disabled={!typed.trim() || Boolean(sending)}
              aria-label={labels.chat_send}
              className="flex size-11 shrink-0 items-center justify-center rounded-full bg-indigo-700 text-white hover:bg-indigo-600 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-700"
            >
              <svg viewBox="0 0 24 24" aria-hidden="true" className="size-5 fill-current">
                <path d="M3.4 20.4 21 12 3.4 3.6 3.4 10.2 15 12 3.4 13.8z" />
              </svg>
            </button>
          </form>
        </footer>
      </div>
    </div>
  );
}

// For the browser's line breaking and fonts. Hinglish is written in Latin letters.
const LANG_TAGS = { en: "en", hinglish: "en-IN", hi: "hi", ta: "ta" };

function Messages({ messages, pending, typing, team }) {
  const end = useRef(null);
  const count = messages.length;
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [count, pending, typing]);

  return (
    <div role="log" aria-live="polite" className="flex-1 space-y-2 overflow-y-auto px-3 py-4">
      {messages.map((message, index) => (
        <Bubble key={index} message={message} team={team} />
      ))}
      {pending && <Bubble message={{ sender: "customer", text: pending }} team={team} />}
      {typing && <Typing />}
      <div ref={end} />
    </div>
  );
}

function Bubble({ message, team }) {
  const mine = message.sender === "customer";
  return (
    <div className={`flex ${mine ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[85%] rounded-2xl px-3.5 py-2 shadow-sm ${mine ? "rounded-br-md bg-indigo-600 text-white" : "rounded-bl-md bg-white text-slate-900"}`}
      >
        {message.sender === "agent" && <p className="text-xs font-semibold text-indigo-700">{team}</p>}
        <p className="whitespace-pre-line break-words text-[15px] leading-relaxed">{message.text}</p>
        <p className={`mt-0.5 text-right text-[11px] ${mine ? "text-indigo-100" : "text-slate-500"}`}>
          {message.sent_at ? TIME.format(new Date(message.sent_at)) : "…"}
        </p>
      </div>
    </div>
  );
}

function Typing() {
  return (
    <div className="flex justify-start" aria-hidden="true">
      <div className="flex gap-1 rounded-2xl rounded-bl-md bg-white px-4 py-3 shadow-sm">
        {[0, 150, 300].map((delay) => (
          <span key={delay} style={{ animationDelay: `${delay}ms` }} className="size-2 rounded-full bg-slate-400 motion-safe:animate-bounce" />
        ))}
      </div>
    </div>
  );
}
