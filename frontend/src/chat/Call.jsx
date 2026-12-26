// The call button, and the bar shown during a call. The transcript appears in the chat above.
import { useEffect, useState } from "react";
import { startCall } from "./call.js";

// calling: a ref the chat uses to tell the agent about an answer given on the screen.
export default function Call({ path, labels, offered, calling }) {
  const [status, setStatus] = useState("idle"); // idle, connecting or live
  const [failed, setFailed] = useState(false);
  const [summary, setSummary] = useState("");
  useEffect(() => () => calling.current?.end(), [calling]); // leaving the page ends the call

  async function start() {
    setFailed(false);
    setSummary("");
    setStatus("connecting");
    try {
      calling.current = await startCall(path, {
        onStatus: setStatus,
        onSummary: setSummary,
        onEnd: (problem) => {
          calling.current = null;
          setStatus("idle");
          setSummary("");
          setFailed(problem);
        },
      });
    } catch {
      setStatus("idle");
      setFailed(true);
    }
  }

  if (status === "idle") {
    return (
      <>
        {failed && (
          <p role="alert" className="text-sm text-rose-700">
            {labels.call_failed}
          </p>
        )}
        {offered && (
          <button
            type="button"
            onClick={start}
            className="flex w-full items-center justify-center gap-2 rounded-full bg-emerald-700 px-4 py-2.5 text-[15px] font-medium text-white hover:bg-emerald-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-700"
          >
            <svg viewBox="0 0 24 24" aria-hidden="true" className="size-5 fill-current">
              <path d="M6.6 10.8a15 15 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 11.4 11.4 0 0 0 3.6.57 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1z" />
            </svg>
            {labels.call_start}
          </button>
        )}
      </>
    );
  }
  return (
    <section aria-live="polite" className="space-y-2 rounded-2xl bg-emerald-50 p-3 ring-1 ring-inset ring-emerald-200">
      <p className="text-sm text-emerald-950">{labels.call_note}</p>
      {summary && <p className="whitespace-pre-line rounded-xl bg-white p-3 text-[15px] text-slate-900">{summary}</p>}
      <button
        type="button"
        disabled={status === "connecting"}
        onClick={() => calling.current?.end()}
        className="w-full rounded-full bg-rose-700 px-4 py-2.5 text-[15px] font-medium text-white hover:bg-rose-600 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-700"
      >
        {status === "connecting" ? "…" : labels.call_end}
      </button>
    </section>
  );
}
