// A small router: the app has three kinds of page, so a library would be more than it needs.
import { createElement, useEffect, useState } from "react";

export function navigate(to, { replace = false } = {}) {
  if (replace) window.history.replaceState(null, "", to);
  else window.history.pushState(null, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

function current() {
  return { path: window.location.pathname, search: window.location.search };
}

export function useLocation() {
  const [location, setLocation] = useState(current);
  useEffect(() => {
    const update = () => setLocation(current());
    window.addEventListener("popstate", update);
    return () => window.removeEventListener("popstate", update);
  }, []);
  return location;
}

// A plain link that changes the page without a reload. Ctrl or Cmd click still opens a new tab.
export function Link({ to, onClick, ...props }) {
  function follow(event) {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(to);
    window.scrollTo(0, 0);
  }
  return createElement("a", { href: to, onClick: follow, ...props });
}
