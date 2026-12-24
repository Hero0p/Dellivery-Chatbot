// One app, two parts: the ops console (/ops) and, from Phase 7, the customer chat (/chat/:token).
import OpsConsole from "./ops/OpsConsole.jsx";
import { useLocation } from "./router.js";

export default function App() {
  const { path, search } = useLocation();
  if (path.startsWith("/chat/")) return <ChatNotReady />;
  return <OpsConsole path={path} search={search} />;
}

function ChatNotReady() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
      <p className="max-w-sm text-center text-slate-600">This chat link is not active yet.</p>
    </main>
  );
}
