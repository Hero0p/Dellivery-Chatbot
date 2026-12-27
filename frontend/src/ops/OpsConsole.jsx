// The ops console: the list (/ops) or one conversation (/ops/c/:id). There is no login.
import { Link } from "../router.js";
import ConversationList from "./ConversationList.jsx";
import ConversationView from "./ConversationView.jsx";

export default function OpsConsole({ path, search }) {
  const match = path.match(/^\/ops\/c\/(\d+)\/?$/);
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-7xl items-center px-4">
          <Link to="/ops" className="font-semibold tracking-tight">
            Dellivery NDR desk
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-4 sm:py-6">
        {match ? <ConversationView id={Number(match[1])} /> : <ConversationList search={search} />}
      </main>
    </div>
  );
}
