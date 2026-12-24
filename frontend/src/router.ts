import { useSyncExternalStore } from "react";

export interface Route { screen: string; id: string | null; params: URLSearchParams }

function read(): Route {
  const [path, search = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [screen = "", id = null] = path.split("/");
  return { screen: screen || "research", id, params: new URLSearchParams(search) };
}
let route = read();
const listeners = new Set<() => void>();
window.addEventListener("hashchange", () => {
  route = read();
  listeners.forEach((l) => l());
});

export const useRoute = () => useSyncExternalStore((l) => (listeners.add(l), () => listeners.delete(l)), () => route);

export function go(path: string, params?: Record<string, string>) {
  const q = params ? new URLSearchParams(params).toString() : "";
  location.hash = `#/${path}${q ? "?" + q : ""}`;
}
