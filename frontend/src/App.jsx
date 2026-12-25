// One app, two parts: the customer's chat (/chat/:token) and the ops console (/ops).
import Chat from "./chat/Chat.jsx";
import OpsConsole from "./ops/OpsConsole.jsx";
import { useLocation } from "./router.js";

export default function App() {
  const { path, search } = useLocation();
  const chat = path.match(/^\/chat\/([^/]+)\/?$/);
  if (chat) return <Chat token={decodeURIComponent(chat[1])} />;
  return <OpsConsole path={path} search={search} />;
}
