// The ops console: the login first, then the list (/ops) or one conversation (/ops/c/:id).
import { useEffect, useState } from "react";
import { api, whenLoggedOut } from "../api.js";
import { Link } from "../router.js";
import ConversationList from "./ConversationList.jsx";
import ConversationView from "./ConversationView.jsx";
import Login from "./Login.jsx";
import { Notice, SECONDARY } from "./ui.jsx";

export default function OpsConsole({ path, search }) {
  const [session, setSession] = useState("checking"); // checking, in, out or unreachable

  useEffect(() => {
    whenLoggedOut(() => setSession("out"));
    api("/api/ops/session")
      .then(() => setSession("in"))
      .catch((problem) => setSession(problem.status === 401 ? "out" : "unreachable"));
  }, []);

  async function logOut() {
    await api("/api/ops/logout", { method: "POST" }).catch(() => {});
    setSession("out");
  }

  if (session === "out") return <Login onLoggedIn={() => setSession("in")} />;
  const match = path.match(/^\/ops\/c\/(\d+)\/?$/);
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between px-4">
          <Link to="/ops" className="font-semibold tracking-tight">
            Dellivery NDR desk
          </Link>
          {session === "in" && (
            <button type="button" onClick={logOut} className={SECONDARY}>
              Log out
            </button>
          )}
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-4 sm:py-6">
        {session === "checking" && <p className="text-sm text-slate-500">Loading…</p>}
        {session === "unreachable" && <Notice tone="error">Cannot reach the server. Reload the page to try again.</Notice>}
        {session === "in" && (match ? <ConversationView id={Number(match[1])} /> : <ConversationList search={search} />)}
      </main>
    </div>
  );
}
