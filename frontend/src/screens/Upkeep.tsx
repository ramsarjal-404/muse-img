import { useCallback, useState } from "react";
import { api, bytes, plural, safeUrl, thumb, when, type Asset, type QueueItem, type SyncStatus } from "../api";
import { useDesk } from "../desk";
import { useData, useLive } from "../live";
import { go } from "../router";
import { Button, Empty, Field, Icon, Toggle, useShell } from "../ui";

const STAGES: [string, string][] = [["", "Everything"], ["active", "In progress"], ["queued", "Waiting"], ["stored", "Saved"], ["rejected", "Unsuitable"], ["duplicate", "Duplicates"], ["restricted", "Restricted"], ["failed", "Failed"], ["surplus", "Not needed"]];
const DOING: Record<string, string> = { queued: "Waiting", downloading: "Downloading", validating: "Checking file", analysing: "Classifying", stored: "Saved", rejected: "Unsuitable", duplicate: "Duplicate", restricted: "Link only", failed: "Failed", surplus: "Not needed" };

export function Queue() {
  const { jobs, revision, state } = useLive();
  const { setFocus } = useDesk();
  const { attempt } = useShell();
  const [stage, setStage] = useState("");
  const [n, setN] = useState(100);
  const beat = Object.values(jobs).reduce((s, j) => s + j.discovered + j.stored + (j.counts.rejected ?? 0), 0);
  const { data, reload } = useData<{ totals: Record<string, number>; items: QueueItem[] }>(`/queue?limit=${n}${stage ? `&status=${stage}` : ""}`, [revision, beat]);
  const t = data?.totals ?? {}, active = (t.downloading ?? 0) + (t.validating ?? 0) + (t.analysing ?? 0);
  const names = state?.source_names ?? {};
  const failedJobs = [...new Set(data?.items.filter((i) => i.status === "failed").map((i) => i.job_id))];
  return (
    <div className="screen">
      <header className="title"><h1>Download queue</h1>{stage === "failed" && failedJobs.length > 0 && <div className="title-tools"><Button icon="reload" onClick={() => void attempt(() => Promise.all(failedJobs.map((id) => api.post(`/queue/retry?job_id=${id}`))), "Trying failed downloads again").then(reload)}>Retry failed</Button></div>}</header>
      <nav className="subnav" aria-label="Filter the queue">
        {STAGES.map(([k, label]) => <button key={k} type="button" aria-pressed={stage === k} onClick={() => (setStage(k), setN(100))}>{label} <small>{(k === "" ? Object.values(t).reduce((a, b) => a + b, 0) : k === "active" ? active : t[k] ?? 0).toLocaleString()}</small></button>)}
      </nav>
      {stage === "restricted" && <References />}
      {data?.items.length === 0 && stage !== "restricted" && <Empty title={stage ? "None right now" : "The queue is empty"}><p>Every image Muse considers passes through here, with the reason it was kept or skipped.</p></Empty>}
      <div className="queue">
        {data?.items.map((i) => (
          <div key={i.id} className={`q ${i.status}`}>
            {i.asset_id ? <button type="button" className="q-img" aria-label={`Details of ${i.title}`} onClick={() => setFocus(i.asset_id)}><img src={thumb(i.asset_id)} alt="" loading="lazy" /></button> : <span className="q-img" />}
            <div><b>{safeUrl(i.page_url) ? <a href={safeUrl(i.page_url)} target="_blank" rel="noreferrer noopener">{i.title || "Untitled"}</a> : i.title || "Untitled"}</b><small>{i.reason?.replace(/^[a-z_]+: /, "") ?? i.artist ?? i.source}</small></div>
            <span className="muted">{names[i.source] ?? i.source}</span><span className="mono">{i.bytes ? bytes(i.bytes) : i.width ? `${i.width}×${i.height}` : ""}</span>
            <span className="state">{["downloading", "validating", "analysing"].includes(i.status) && <i className="lamp" />}{DOING[i.status]}</span>
          </div>
        ))}
      </div>
      {data && data.items.length === n && n < 500 && <Button onClick={() => setN(Math.min(500, n + 100))}>Show more</Button>}
    </div>
  );
}

interface Ref { id: number; source: string; page_url: string; title: string; artist: string | null; license: string | null; reason: string }
function References() {
  const { state } = useLive();
  const { data } = useData<Ref[]>("/references");
  if (!data?.length) return <Empty title="No restricted images"><p>When a site does not allow downloads, Muse keeps the project link and creator here instead of the file.</p></Empty>;
  return <div className="queue">{data.map((r) => <div key={r.id} className="q restricted"><span className="q-img"><Icon name="link" /></span><div><b>{safeUrl(r.page_url) ? <a href={safeUrl(r.page_url)} target="_blank" rel="noreferrer noopener">{r.title || r.page_url}</a> : r.title}</b><small>{[r.artist, r.reason].filter(Boolean).join(". ")}</small></div><span className="muted">{state?.source_names[r.source] ?? r.source}</span><span /><span className="state">Link only</span></div>)}</div>;
}

// -- duplicates ----------------------------------------------------------------------------------
interface Dup { id: number; asset_id: string; kept_title: string; title: string | null; page_url: string | null; kind: string; similarity: number; created_at: string }
const KIND: Record<string, string> = { exact: "Same file", perceptual: "Same picture, different file", semantic: "Nearly the same picture" };

export function Duplicates() {
  const { revision } = useLive();
  const { batch, setStage, setFocus } = useDesk();
  const [level, setLevel] = useState(0.93);
  const pairs = useData<{ a: Asset; b: Asset; similarity: number }[]>(`/duplicates/similar?threshold=${level}`, [revision]);
  const { data: skipped } = useData<{ kinds: Record<string, number>; items: Dup[] }>("/duplicates", [revision]);
  const [kept, setKept] = useState<Set<string>>(new Set());
  const open = pairs.data?.filter((p) => !kept.has(p.a.id + p.b.id));
  return (
    <div className="screen">
      <header className="title"><h1>Duplicates</h1>
        <div className="title-tools"><label className="inline">Show pairs at least <input type="range" min={0.85} max={0.99} step={0.01} value={level} onChange={(e) => setLevel(Number(e.target.value))} /> <span className="mono">{Math.round(level * 100)}%</span> alike</label></div></header>
      {open?.length === 0 && <Empty title="No look-alikes in the library"><p>Move the slider to compare images that are less alike.</p></Empty>}
      <div className="pairs">
        {open?.map((p) => (
          <div key={p.a.id + p.b.id} className="pair">
            {[p.a, p.b].map((x, i) => (
              <div key={x.id}>
                <button type="button" onClick={() => setStage({ items: [p.a, p.b], at: i })} aria-label={`Preview ${x.title}`}><img src={thumb(x.id)} alt="" loading="lazy" /></button>
                <b>{x.title}</b><small className="mono">{x.width}×{x.height} {bytes(x.file_size)}</small>
                <Button icon="trash" onClick={() => void batch([x.id], "trash")}>Move to bin</Button>
              </div>
            ))}
            <footer><span className="mono">{(p.similarity * 100).toFixed(1)}% alike</span><Button onClick={() => setKept(new Set([...kept, p.a.id + p.b.id]))}>Keep both</Button></footer>
          </div>
        ))}
      </div>
      {!!skipped?.items.length && (
        <section className="panel"><h2>Copies Muse did not save</h2><p className="hint">{Object.entries(skipped.kinds).map(([k, n]) => `${KIND[k] ?? k}: ${n}`).join(". ")}</p>
          <div className="queue">{skipped.items.slice(0, 100).map((d) => <div key={d.id} className="q"><button type="button" className="q-img" aria-label={`Details of ${d.kept_title}`} onClick={() => setFocus(d.asset_id)}><img src={thumb(d.asset_id)} alt="" loading="lazy" /></button><div><b>{d.title ?? "Untitled"}</b><small>Already kept as {d.kept_title}</small></div><span className="muted">{KIND[d.kind] ?? d.kind}</span><span className="mono">{(d.similarity * 100).toFixed(0)}%</span><span className="muted">{when(d.created_at)}</span></div>)}</div></section>
      )}
    </div>
  );
}

// -- github ----------------------------------------------------------------------------------------
interface Repo { full_name: string; private: boolean; url: string; default_branch: string }
const MODES: ["metadata" | "thumbnails" | "full", string, string][] = [
  ["metadata", "Details only", "Titles, creators, sources, licences, palettes and tags. No image files."],
  ["thumbnails", "Details and small previews", "Adds previews of images whose licence, or your own permission, allows sharing."],
  ["full", "Full-size files", "Adds the original files of images whose licence, or your own permission, allows sharing."]];

export function GitHub() {
  const { state } = useLive();
  const { attempt, ask, say } = useShell();
  const { data, reload } = useData<SyncStatus>("/github", [state?.sync]);
  const [token, setToken] = useState("");
  const [repos, setRepos] = useState<Repo[] | null>(null);
  const [code, setCode] = useState<{ user_code: string; verification_uri: string } | null>(null);
  const cfg = state?.settings.github;
  const account = useData<{ login: string }>(data?.connected ? "/github/account" : null, [data?.connected]);
  const { refresh } = useLive();
  const done = useCallback(() => (refresh(), reload()), [refresh, reload]);
  if (!data || !cfg) return <div className="screen" />;
  const set = (patch: Record<string, unknown>) => attempt(() => api.patch("/settings", { github: patch })).then(done);
  const connect = async () => {
    const user = await attempt(() => api.post<{ login: string }>("/github/connect", { token }));
    setToken("");
    if (user) (say(`Connected as ${user.login}`), done());
  };
  const device = async () => {
    const d = await attempt(() => api.post<{ user_code: string; verification_uri: string; interval: number; expires_in: number }>("/github/device"));
    if (!d) return;
    setCode(d);
    for (let waited = 0; waited < d.expires_in; waited += d.interval + 1) {
      await new Promise((r) => setTimeout(r, (d.interval + 1) * 1000));
      const r = await attempt(() => api.post<{ user: { login: string } | null }>("/github/device/check"));
      if (!r) break;
      if (r.user) { say(`Connected as ${r.user.login}`); done(); break; }
    }
    setCode(null);
  };
  const create = async () => {
    const name = await ask({ title: "Create a private repository", confirm: "Create repository", input: { label: "Name", value: "muse-library" }, text: `It is created on GitHub under ${account.data?.login ?? "your account"} and is visible only to you.` });
    if (name && (await attempt(() => api.post("/github/repositories", { name }), "Repository created"))) done();
  };
  return (
    <div className="screen narrow">
      <header className="title"><h1>GitHub</h1>
        <div className="title-tools"><Button look="solid" icon="reload" disabled={!data.configured || data.running} onClick={() => void attempt(() => api.post("/github/sync")).then(done)}>{data.running ? data.step ?? "Working" : "Sync now"}</Button></div></header>

      <div className="sync-line">
        <span className={`lamp ${data.running ? "" : data.last?.status === "failed" || data.conflict ? "off bad" : "off"}`} />
        <p>{!data.configured ? "No repository chosen yet. Your library stays on this computer." : data.running ? `${data.step ?? "Working"}…` : data.conflict ? `${plural(data.conflict.length, "file")} changed in the repository` : data.last?.status === "failed" ? data.last.error
          : data.pending ? `${plural(data.pending, "image")} changed since the last sync` : `Up to date, last synced ${when(data.last_success?.at)}`}
          {data.retry_at && !data.running && <small>Muse tries again {when(data.retry_at)}.</small>}</p>
      </div>
      {data.conflict && (
        <div className="flagged"><p>Someone edited {plural(data.conflict.length, "file")} in the repository since your last sync: {data.conflict.slice(0, 3).map((f) => f.split("/").at(-1)).join(", ")}{data.conflict.length > 3 && " and more"}. Nothing was overwritten.</p>
          <Button onClick={() => void attempt(() => api.post("/github/sync?keep=remote")).then(done)}>Keep the repository’s</Button><Button onClick={() => void attempt(() => api.post("/github/sync?keep=mine")).then(done)}>Use mine</Button></div>
      )}
      {data.size_warning && <p className="flagged">The repository holds {bytes(data.repo_bytes)}. GitHub recommends staying under 1 GB. Choose “Details only”, or connect an object store in Settings.</p>}

      <section className="panel">
        <h2>Account</h2>
        {data.connected ? <div className="line"><div><b>{account.data?.login ?? (account.error ? "Not reachable" : "…")}</b><small>{account.error ?? "The token is kept in Windows Credential Manager"}</small></div><Button onClick={() => void attempt(() => api.del("/github/connect"), "Disconnected").then(done)}>Disconnect</Button></div> : <>
          <Field label="Access token" hint={<>Create a <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noreferrer noopener">fine-grained token</a> with read and write access to Contents of one repository. To let Muse create the repository, also allow Administration.</>}>
            {(id) => <><input id={id} type="password" autoComplete="off" value={token} placeholder="github_pat_…" onChange={(e) => setToken(e.target.value)} /><Button look="solid" disabled={token.length < 10} onClick={() => void connect()}>Connect</Button></>}
          </Field>
          {cfg.oauth_client_id && !code && <Button onClick={() => void device()}>Sign in with a code instead</Button>}
          {code && <p className="flagged">Enter <b className="mono">{code.user_code}</b> at <a href={safeUrl(code.verification_uri)} target="_blank" rel="noreferrer noopener">{code.verification_uri}</a>. Muse continues by itself.</p>}
        </>}
      </section>

      <section className="panel">
        <h2>Repository</h2>
        <div className="line"><div><b>{data.repository || "None chosen"}</b>{data.configured && <small>Branch {cfg.branch}. {data.repo_bytes ? `${bytes(data.repo_bytes)} so far` : "Nothing sent yet"}</small>}</div>
          {data.connected && <><Button onClick={() => void attempt(() => api.get<Repo[]>("/github/repositories")).then((r) => r && setRepos(r))}>Choose</Button><Button icon="plus" onClick={() => void create()}>Create private</Button></>}</div>
        {repos && <div className="pick-list">{repos.map((r) => <button key={r.full_name} type="button" onClick={() => (setRepos(null), void set({ repository: r.full_name, remote_url: "", branch: r.default_branch }))}><b>{r.full_name}</b><small>{r.private ? "Private" : "Public"}</small></button>)}{!repos.length && <p className="hint">This token cannot write to any repository yet.</p>}</div>}
        <div className="line"><div><b>Sync after every research job</b><small>Also after a failed attempt, once the connection is back</small></div><Toggle label="Sync automatically" on={cfg.auto_sync} onChange={(v) => void set({ auto_sync: v })} /></div>
        <div className="line"><div><b>Allow a public repository</b><small>Off means Muse refuses to push anywhere the public can see</small></div><Toggle label="Allow public repositories" on={cfg.allow_public} onChange={(v) => void set({ allow_public: v })} /></div>
      </section>

      <section className="panel">
        <h2>What is sent</h2>
        <div className="modes" role="radiogroup" aria-label="What is sent">{MODES.map(([k, name, text]) => <button key={k} type="button" role="radio" aria-checked={cfg.mode === k} onClick={() => void set({ mode: k })}><b>{name}</b><span>{text}</span></button>)}</div>
        <p className="hint">{data.shareable.toLocaleString()} of {state.counts.images.toLocaleString()} images may be shared as files. Change this per image in its details.</p>
        {cfg.mode === "full" && <div className="line"><div><b>Store files with Git LFS</b><small>{data.lfs ? "Recommended for large libraries. Uses your GitHub LFS quota." : "Git LFS is not installed on this computer"}</small></div><Toggle label="Use Git LFS" disabled={!data.lfs} on={cfg.use_lfs} onChange={(v) => void set({ use_lfs: v })} /></div>}
      </section>

      {!!data.history?.length && <section className="panel"><h2>Sync history</h2><table><thead><tr><th>When</th><th>Result</th><th>Commit</th></tr></thead><tbody>
        {data.history.map((h) => <tr key={h.id} className={h.status}><td>{when(h.at)}</td><td>{h.status === "failed" ? h.error : h.message}</td><td className="mono">{h.status === "pushed" ? h.commit_sha?.slice(0, 7) : ""}</td></tr>)}</tbody></table></section>}
      {!data.configured && <p className="hint">Prefer another git host? <button type="button" className="quiet-link" onClick={() => go("settings", { part: "storage" })}>Enter its address in Settings</button></p>}
    </div>
  );
}
