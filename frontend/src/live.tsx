import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, type AppState, type Job, type LogEntry, type SyncStatus } from "./api";

/** Everything shown as live comes from the server's event stream; nothing is estimated here. */
interface Live {
  state: AppState | null;
  jobs: Record<string, Job>;
  log: LogEntry[];
  connected: boolean;
  /** Increases whenever the library's contents changed, so screens can reload. */
  revision: number;
  refresh: () => void;
}
const Ctx = createContext<Live>({ state: null, jobs: {}, log: [], connected: false, revision: 0, refresh: () => {} });
export const useLive = () => useContext(Ctx);

type Message =
  | ({ type: "event" } & LogEntry)
  | { type: "progress"; job: Job }
  | { type: "sync"; status: SyncStatus }
  | { type: "asset" | "library" | "settings" };

export function LiveProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AppState | null>(null);
  const [jobs, setJobs] = useState<Record<string, Job>>({});
  const [log, setLog] = useState<LogEntry[]>([]);
  const [connected, setConnected] = useState(false);
  const [revision, setRevision] = useState(0);
  const timer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    try {
      const s = await api.get<AppState>("/state");
      setState(s);
      setJobs((old) => ({ ...old, ...Object.fromEntries(s.jobs.map((j) => [j.id, j])) }));
    } catch {
      /* the connection banner already says so */
    }
  }, []);
  const changed = useCallback(() => {
    if (timer.current) return;
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      setRevision((r) => r + 1);
      void load();
    }, 700);
  }, [load]);

  useEffect(() => {
    const source = new EventSource("/api/events");
    source.onopen = () => {
      setConnected(true);
      void load();
      api.get<LogEntry[]>("/log?limit=200").then((rows) => setLog(rows.reverse()), () => {});
    };
    source.onerror = () => setConnected(false);
    source.onmessage = (e) => {
      const m = JSON.parse(e.data as string) as Message;
      if (m.type === "event") {
        setLog((l) => [...l.slice(-599), m]);
        if (["saved", "category", "finished", "import", "model"].includes(m.kind)) changed();
      } else if (m.type === "progress") setJobs((j) => ({ ...j, [m.job.id]: m.job }));
      else if (m.type === "sync") setState((s) => s && { ...s, sync: m.status });
      else changed();
    };
    const poll = window.setInterval(() => document.visibilityState === "visible" && void load(), 15000);
    return () => {
      source.close();
      clearInterval(poll);
    };
  }, [changed, load]);

  return <Ctx.Provider value={{ state, jobs, log, connected, revision, refresh: changed }}>{children}</Ctx.Provider>;
}

/** Fetch and refetch when `deps` change. Keeps old data on screen while loading. */
export function useData<T>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!path) return;
    let current = true;
    api.get<T>(path).then(
      (d) => current && (setData(d), setError(null)),
      (e: Error) => current && setError(e.message),
    );
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tick, ...deps]);
  return { data, error, reload: useCallback(() => setTick((t) => t + 1), []), setData };
}
