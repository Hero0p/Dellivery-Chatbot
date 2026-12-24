// One shared password for the desk. The server keeps the session in a secure cookie.
import { useState } from "react";
import { api } from "../api.js";
import { FIELD, Notice, PRIMARY } from "./ui.jsx";

export default function Login({ onLoggedIn }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/api/ops/login", { method: "POST", body: { password } });
      onLoggedIn();
    } catch (problem) {
      setError(problem.message);
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-slate-50 p-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl bg-white p-6 ring-1 ring-slate-200">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">Dellivery NDR desk</h1>
          <p className="mt-1 text-sm text-slate-600">Log in with the desk password.</p>
        </div>
        <label className="block space-y-1">
          <span className="text-sm font-medium text-slate-700">Password</span>
          <input
            type="password"
            autoComplete="current-password"
            autoFocus
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className={FIELD}
          />
        </label>
        {error && <Notice tone="error">{error}</Notice>}
        <button type="submit" disabled={busy || !password} className={`${PRIMARY} w-full`}>
          {busy ? "Logging in…" : "Log in"}
        </button>
      </form>
    </main>
  );
}
