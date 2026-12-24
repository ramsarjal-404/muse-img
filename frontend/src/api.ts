export interface Asset {
  id: string; title: string; artist: string | null; artist_url: string | null; source_platform: string; source_url: string | null;
  category: string; subcategory: string | null; category_id: number | null; styles: string[]; colors: string[]; description: string | null;
  composition: string | null; texture: string | null; mood: string | null; width: number; height: number; format: string; file_size: number;
  license: string; license_url: string | null; license_source: string | null; github_sync_allowed: boolean; local_path: string;
  classification_confidence: number | null; needs_review: boolean; review_reason: string | null; favourite: boolean; relevance: number | null;
  quality: number | null; job_id: string | null; trashed: boolean; collected_at: string; score?: number;
}
export interface AssetDetail extends Asset {
  file: string; attribution: string | null; tags: Record<string, string[]>; palette: { hex: string; share: number }[];
  measurements: Record<string, unknown>; note: string | null; query: string | null; sync_override: boolean | null;
  also_in: { id: number; path: string; score: number }[]; collections: { id: number; name: string }[];
}
export interface Category {
  id: number | null; name: string; parent_id: number | null; origin: string; count: number; total: number; virtual: number; covers: string[]; children: Category[];
}
export interface Collection {
  id: number; name: string; description: string | null; rule: Rule | null; count: number; covers: string[];
}
export interface Rule { q: string; filters: Record<string, unknown> }
export type JobStatus = "queued" | "running" | "paused" | "completed" | "partial" | "stopped" | "cancelled" | "failed" | "interrupted";
export interface Job {
  id: string; objective: string; status: JobStatus; target: number; stored: number; progress: number; counts: Record<string, number>; discovered: number;
  waiting: number; active: number; restricted: number; projects: number; searches: number; bytes: number; elapsed_s: number;
  now: { source: string | null; query: string | null }; message: string | null; resting: Record<string, string>; created_at: string; finished_at: string | null;
  summary: string | null; options: Record<string, unknown>;
}
export interface JobQuery { source: string; query: string; origin: string; status: string; pages: number; projects: number; discovered: number; seen: number; accepted: number }
export interface Report {
  summary: string; stored: number; target: number; shortfall: number; shortfall_reason: string | null; considered: number; outcomes: Record<string, number>;
  rejected_reasons: Record<string, number>; failures: { title: string; source: string; page_url: string | null; reason: string }[]; restricted_references: number;
  resting_sources: Record<string, string>; folders: Record<string, number>; sources: Record<string, number>; licenses: Record<string, number>; artists: number;
  needs_review: number; bytes: number; median_megapixels: number | null; variety: number | null;
}
export interface JobDetail extends Job { plan: Plan | null; report: Report | null; queries: JobQuery[] }
export interface Plan { topic: string; nodes: string[]; medium: string; continuous: boolean; target: number; queries: { source: string; text: string }[] }
export interface LogEntry { id: number; ts: number; job_id: string | null; level: "info" | "warning" | "error"; kind: string; message: string; data: Record<string, unknown> }
export interface SyncEntry { id: number; at: string; mode: string; status: string; commit_sha: string | null; message: string | null; files: number; images: number; error: string | null; attempts: number }
export interface SyncStatus {
  configured: boolean; repository: string; mode: "metadata" | "thumbnails" | "full"; auto_sync: boolean; running: boolean; step: string | null; pending: number;
  last: SyncEntry | null; last_success: SyncEntry | null; repo_bytes: number; size_warning: boolean; conflict: string[] | null; retry_at: string | null;
  connected: boolean; git: boolean; lfs: boolean; shareable: number; history?: SyncEntry[];
}
export interface LivePage { id: number; url: string; title: string; action: string; started: number; frame_at: number; has_frame: boolean }
export interface BrowserState { running: boolean; headless: boolean; login_open: boolean; active: number; pages: LivePage[] }
export interface Source {
  name: string; label: string; homepage: string; kind: string; policy: string; needs_key: string | null; ready: boolean; status: string; mode: "download" | "reference";
  enabled: boolean; resting_s: number; custom: boolean; images: number;
}
export interface CustomSite {
  id: string; name: string; url: string; search_url: string; mode: "download" | "reference"; license: string; license_url: string; permission_note: string;
  max_pages: number; enabled: boolean; allow_local: boolean;
}
export interface Settings {
  library_path: string; contact: string; theme: "system" | "dark" | "light";
  browser: { headless: boolean; channel: string; page_timeout_s: number; max_scrolls: number; live_frames: boolean };
  limits: Record<string, number>;
  quality: Record<string, number> & { reject_watermarks: boolean };
  ai: { vision_model: string; threads: number; review_threshold: number; emergent_min_images: number; ollama_enabled: boolean; ollama_url: string; ollama_model: string };
  github: {
    repository: string; remote_url: string; branch: string; mode: "metadata" | "thumbnails" | "full"; auto_sync: boolean; allow_public: boolean; oauth_client_id: string;
    use_lfs: boolean; warn_repo_mb: number; max_file_mb: number; author_name: string; author_email: string;
  };
  object_store: { kind: "none" | "folder" | "s3"; folder: string; endpoint: string; region: string; bucket: string; prefix: string };
  sources: Record<string, { enabled: boolean; mode: string; weight: number }>;
  custom_sites: CustomSite[];
}
export interface AppState {
  version: string; library: string; usage: { images: number; bytes: number; free_bytes: number; total_bytes: number }; storage_problem: string | null;
  counts: { images: number; review: number; favourites: number; trash: number; duplicates: number; references: number; artists: number };
  jobs: Job[]; model: { installed: boolean; download: { active: boolean; file?: string; done?: number; total?: number; error?: string | null } };
  sync: SyncStatus; browser: BrowserState; settings: Settings; source_names: Record<string, string>;
}
export interface QueueItem {
  id: number; job_id: string; source: string; title: string; artist: string | null; page_url: string | null; license: string | null; status: string; reason: string | null;
  attempts: number; bytes: number | null; asset_id: string | null; width: number | null; height: number | null; updated_at: string; objective: string;
}
export interface Understood { kind: string; value: string; hex?: string }

export class ApiError extends Error {}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: body && !(body instanceof FormData) ? { "Content-Type": "application/json" } : undefined,
      body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Muse is not responding. It may be starting or closed.");
  }
  if (!res.ok) {
    const problem = (await res.json().catch(() => null)) as { error?: string } | null;
    throw new ApiError(problem?.error ?? `Something went wrong (HTTP ${res.status})`);
  }
  return (await res.json()) as T;
}

export const api = {
  get: <T,>(path: string) => request<T>("GET", path),
  post: <T,>(path: string, body?: unknown) => request<T>("POST", path, body),
  patch: <T,>(path: string, body: unknown) => request<T>("PATCH", path, body),
  put: <T,>(path: string, body: unknown) => request<T>("PUT", path, body),
  del: <T,>(path: string) => request<T>("DELETE", path),
};

export const thumb = (id: string) => `/api/assets/${id}/thumb`;
export const original = (id: string) => `/api/assets/${id}/file`;

export function query(params: Record<string, unknown>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    if (Array.isArray(v)) v.forEach((x) => q.append(k, String(x)));
    else q.set(k, String(v));
  }
  const s = q.toString();
  return s ? "?" + s : "";
}

export const words = (name: string) => (name === "UI-UX" ? "UI/UX" : name === "3D-Rendering" ? "3D rendering" : name.replaceAll("-", " "));
export function bytes(n: number): string {
  if (n < 1e6) return `${Math.round(n / 1e3)} KB`;
  return n < 1e9 ? `${(n / 1e6).toFixed(n < 1e7 ? 1 : 0)} MB` : `${(n / 1e9).toFixed(1)} GB`;
}
export function span(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60 ? `${s % 60} s` : ""}`.trim();
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}
export function when(iso: string | null | undefined): string {
  if (!iso) return "never";
  const d = new Date(iso), mins = (Date.now() - d.getTime()) / 60000;
  if (mins < -1) return `at ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  if (mins < 1) return "just now";
  if (mins < 60) return `${Math.floor(mins)} min ago`;
  if (mins < 1440) return `${Math.floor(mins / 60)} h ago`;
  return d.toLocaleDateString([], { day: "numeric", month: "short", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
}
export const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;
/** Only http(s) links from collected metadata are ever made clickable. */
export const safeUrl = (u: string | null | undefined) => (u && /^https?:\/\//i.test(u) ? u : undefined);
