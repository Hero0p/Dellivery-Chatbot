// Every call to our own API. It is the same site, so the session cookie goes along by itself.
import { useEffect, useRef, useState } from "react";

export const POLL_MS = 2500; // CLAUDE.md: poll every 2 to 3 seconds, no WebSockets

let onLoggedOut = () => {};

// The console sets this, so a session that ends mid-use goes back to the login.
export function whenLoggedOut(handler) {
  onLoggedOut = handler;
}

export async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== "/api/ops/login") onLoggedOut();
  if (!response.ok) {
    // The server writes these messages for people. A list is a form check: show it plainly.
    const message = typeof data.detail === "string" ? data.detail : "That did not work. Check the fields and try again.";
    throw Object.assign(new Error(message), { status: response.status });
  }
  return data;
}

// Load now, then again every POLL_MS while the tab is visible. A new key loads at once,
// and so does refresh(), after the desk does something. show(data) puts in a fresher answer,
// such as the reply to a message just sent, and a poll already on its way cannot replace it.
export function usePolling(load, key) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [nonce, setNonce] = useState(0);
  const shown = useRef(0);

  useEffect(() => {
    let stopped = false;
    let timer;
    async function tick() {
      if (!document.hidden) {
        const before = shown.current;
        try {
          const result = await load();
          if (!stopped && before === shown.current) {
            setData(result);
            setError(null);
          }
        } catch (problem) {
          if (!stopped) setError(problem);
        }
      }
      if (!stopped) timer = setTimeout(tick, POLL_MS);
    }
    tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
    // load changes on every render; key says when it loads something different.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, nonce]);

  function show(fresh) {
    shown.current += 1;
    setData(fresh);
    setError(null);
  }

  return { data, error, refresh: () => setNonce((n) => n + 1), show };
}
