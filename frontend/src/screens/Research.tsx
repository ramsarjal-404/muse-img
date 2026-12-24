import { useEffect, useMemo, useState } from "react";
import { api, bytes, plural, span, thumb, when, words, type Asset, type Job, type JobDetail, type LogEntry, type Plan, type Source } from "../api";
import { useDesk } from "../desk";
import { useData, useLive } from "../live";
import { go, useRoute } from "../router";
import { Bar, Button, Empty, Icon, Menu, useShell } from "../ui";

const IDEAS = ["Collect 50 editorial illustrations", "Collect 40 Japanese woodblock prints", "Collect 30 vintage travel posters", "Collect 60 cinematic landscape photographs", "Explore different illustration styles", "Continuously expand my visual design library"];
export const LIVE = ["queued", "running", "paused"];
export const STATUS: Record<string, string> = { queued: "Waiting", running: "Working", paused: "Paused", completed: "Complete", partial: "Finished short", stopped: "Stopped", cancelled: "Cancelled", failed: "Failed", interrupted: "Interrupted" };

export function Research() {
  const { jobs, state, log } = useLive();
  const { attempt } = useShell();
  const [text, setText] = useState("");
  const [target, setTarget] = useState("");
  const [minutes, setMinutes] = useState("");
  const [repeat, setRepeat] = useState("");
  const [only, setOnly] = useState<string[]>([]);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [busy, setBusy] = useState(false);
  const sources = useData<Source[]>("/sources", [state?.settings.sources]).data ?? [];
  const body = useMemo(() => ({ objective: text, target: target ? Number(target) : null, max_minutes: minutes ? Number(minutes) : null, repeat_minutes: repeat ? Number(repeat) : null, sources: only.length ? only : null }), [text, target, minutes, repeat, only]);

  useEffect(() => {
    if (text.trim().length < 4) return setPlan(null);
    const t = setTimeout(() => api.post<Plan>("/plan", body).then(setPlan, () => setPlan(null)), 350);
    return () => clearTimeout(t);
  }, [body, text]);

  const start = async () => {
    setBusy(true);
    const job = await attempt(() => api.post<Job>("/jobs", body));
    setBusy(false);
    if (job) (setText(""), setTarget(""), setPlan(null));
  };
  const active = Object.values(jobs).filter((j) => LIVE.includes(j.status)).sort((a, b) => a.created_at.localeCompare(b.created_at));
  const recent = Object.values(jobs).filter((j) => !LIVE.includes(j.status)).sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  const ready = sources.filter((s) => s.ready);

  return (
    <div className="screen research">
      <section className="brief">
        <h1>What should Muse look for?</h1>
        <form onSubmit={(e) => (e.preventDefault(), void start())}>
          <textarea aria-label="Research brief" rows={2} value={text} autoFocus placeholder="Collect 50 editorial illustrations" onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && (e.preventDefault(), text.trim().length > 3 && void start())} />
          <div className="brief-row">
            <label>Images <input type="number" min={1} max={5000} placeholder={String(plan?.target ?? state?.settings.limits.default_target ?? 50)} value={target} onChange={(e) => setTarget(e.target.value)} /></label>
            <label>At most <input type="number" min={1} max={1440} placeholder={String(state?.settings.limits.max_runtime_minutes ?? 60)} value={minutes} onChange={(e) => setMinutes(e.target.value)} /> min</label>
            <label>Repeat <select value={repeat} onChange={(e) => setRepeat(e.target.value)}><option value="">once</option><option value="360">every 6 hours</option><option value="1440">every day</option><option value="10080">every week</option></select></label>
            <Menu label="Sources" icon="down" text={only.length ? `${only.length} of ${ready.length} sources` : `All ${ready.length} sources`} items={ready.map((s) => ({ label: `${!only.length || only.includes(s.name) ? "✓ " : "   "}${s.label}`, run: () => { const cur = only.length ? only : ready.map((r) => r.name); const next = cur.includes(s.name) ? cur.filter((n) => n !== s.name) : [...cur, s.name]; setOnly(next.length === ready.length ? [] : next); } }))} />
            <Button type="submit" look="solid" busy={busy} disabled={text.trim().length < 4}>Start research</Button>
          </div>
        </form>
        {plan ? (
          <div className="plan">
            <p>Muse will look for <b>{plural(plan.target, "image")}</b> {plan.nodes.length ? <>for {plan.nodes.slice(0, 6).map((n) => <span key={n} className="chip">{words(n.split("/").at(-1)!)}</span>)}</> : <>about <b>{plan.topic}</b></>}</p>
            <p className="hint">First searches: {[...new Set(plan.queries.map((x) => x.text.replace("Category:", "")))].slice(0, 7).join(", ")}{plan.continuous && ". Repeats every day while Muse is open."}</p>
          </div>
        ) : <div className="ideas">{IDEAS.map((i) => <button key={i} type="button" onClick={() => setText(i)}>{i}</button>)}</div>}
        {state && !state.model.installed && <ModelNotice />}
        {state?.storage_problem && <p className="flagged">{state.storage_problem}. Research pauses until there is room.</p>}
      </section>

      {active.map((j) => <JobStrip key={j.id} job={j} log={log} />)}
      {!active.length && recent && <JobStrip job={recent} log={log} />}
    </div>
  );
}

export function ModelNotice() {
  const { state, refresh } = useLive();
  const { attempt } = useShell();
  const d = state?.model.download;
  return (
    <div className="flagged">
      <p>Muse needs its local vision model to understand images. It is an 820 MB download from Hugging Face and then works offline.{d?.error && <><br />{d.error}</>}</p>
      {d?.active ? <Bar value={d.total ? (d.done ?? 0) / d.total : 0} /> : <Button look="solid" onClick={() => void attempt(() => api.post("/model/download")).then(refresh)}>{d?.error ? "Continue download" : "Download model"}</Button>}
    </div>
  );
}

export function JobControls({ job }: { job: Job }) {
  const { attempt, ask } = useShell();
  const { refresh } = useLive();
  const act = (a: string) => void attempt(() => api.post(`/jobs/${job.id}/${a}`)).then(refresh);
  return (
    <div className="controls">
      {job.status === "running" && <Button icon="pause" onClick={() => act("pause")}>Pause</Button>}
      {["paused", "stopped", "partial", "failed", "interrupted"].includes(job.status) && <Button icon="play" onClick={() => act("resume")}>Resume</Button>}
      {LIVE.includes(job.status) && <Button icon="stop" look="quiet" onClick={() => act("stop")}>Stop</Button>}
      {LIVE.includes(job.status) && <Menu label="More job actions" items={[{ label: "Cancel for good…", danger: true, run: () => void ask({ title: "Cancel this research?", text: "Images already saved stay in the library. A cancelled job cannot be resumed.", confirm: "Cancel research", danger: true }).then<unknown>((ok) => ok && act("cancel")) }]} />}
    </div>
  );
}

const TALLY: [string, (j: Job) => number][] = [["Projects opened", (j) => j.projects], ["Images found", (j) => j.discovered], ["Saved", (j) => j.stored], ["Waiting", (j) => j.waiting], ["Unsuitable", (j) => j.counts.rejected ?? 0],
  ["Duplicates", (j) => j.counts.duplicate ?? 0], ["Restricted", (j) => Math.max(j.counts.restricted ?? 0, j.restricted)], ["Failed", (j) => j.counts.failed ?? 0]];

export function Tally({ job }: { job: Job }) {
  return <dl className="tally">{TALLY.map(([label, get]) => <div key={label}><dd className="mono">{get(job).toLocaleString()}</dd><dt>{label}</dt></div>)}<div><dd className="mono">{bytes(job.bytes)}</dd><dt>On disk</dt></div></dl>;
}

function JobStrip({ job, log }: { job: Job; log: LogEntry[] }) {
  const { revision } = useLive();
  const { setStage } = useDesk();
  const { data } = useData<{ items: Asset[] }>(`/assets?job_id=${job.id}&limit=40`, [revision]);
  const lines = log.filter((l) => l.job_id === job.id).slice(-9).reverse();
  const running = job.status === "running";
  return (
    <section className={`strip ${job.status}`}>
      <header>
        <div>
          <span className="state">{running && <i className="lamp" />}{STATUS[job.status]}</span>
          <h2><button type="button" onClick={() => go(`history/${job.id}`)}>{job.objective}</button></h2>
        </div>
        <span className="mono big">{job.stored}<small>/{job.target}</small></span>
        <JobControls job={job} />
      </header>
      <Bar value={job.progress} tone={running ? "live" : ""} />
      <p className="now"><span>{running && job.now.source ? <>{job.now.source}: <b>{job.now.query?.replace("Category:", "")}</b></> : job.summary ?? job.message ?? " "}</span><span className="mono">{span(job.elapsed_s)}</span></p>
      <div className="film">
        {(data?.items ?? []).map((a, i) => (
          <button key={a.id} type="button" title={a.title} aria-label={a.title} onClick={() => setStage({ items: data!.items, at: i })}><img src={thumb(a.id)} alt="" loading="lazy" style={{ aspectRatio: `${a.width}/${a.height}` }} /></button>
        ))}
        {!data?.items.length && <p className="hint">Saved images appear here one by one.</p>}
      </div>
      <Tally job={job} />
      {lines.length > 0 && <Log lines={lines} />}
    </section>
  );
}

export function Log({ lines }: { lines: LogEntry[] }) {
  return (
    <ol className="log">
      {lines.map((l) => (
        <li key={l.id} className={`${l.level} k-${l.kind.replace(".", "-")}`}><time className="mono">{new Date(l.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</time><span>{l.message}</span></li>
      ))}
    </ol>
  );
}

// -- history ------------------------------------------------------------------------------------
interface Schedule { id: number; objective: string; interval_minutes: number; next_run: string; enabled: boolean }

export function History() {
  const { id } = useRoute();
  return id ? <JobPage id={id} /> : <JobList />;
}

function JobList() {
  const { jobs, revision } = useLive();
  const { ask, attempt } = useShell();
  const { data, reload } = useData<Job[]>("/jobs", [revision, Object.keys(jobs).length]);
  const schedules = useData<Schedule[]>("/schedules", [revision]);
  return (
    <div className="screen">
      <header className="title"><h1>Research history</h1></header>
      {schedules.data && schedules.data.length > 0 && (
        <section className="panel">
          <h2>Repeating</h2>
          {schedules.data.map((s) => (
            <div key={s.id} className="line"><div><b>{s.objective}</b><small>{s.enabled ? `Next round ${when(s.next_run)}` : "Switched off"}, every {s.interval_minutes >= 1440 ? plural(Math.round(s.interval_minutes / 1440), "day") : plural(Math.round(s.interval_minutes / 60), "hour")} while Muse is open</small></div>
              <Button onClick={() => void attempt(() => api.patch(`/schedules/${s.id}`, { enabled: !s.enabled })).then(schedules.reload)}>{s.enabled ? "Switch off" : "Switch on"}</Button>
              <Button icon="trash" look="quiet" aria-label="Delete schedule" onClick={() => void attempt(() => api.del(`/schedules/${s.id}`), "Schedule deleted").then(schedules.reload)} /></div>
          ))}
        </section>
      )}
      {data?.length === 0 && <Empty title="No research yet"><Button look="solid" onClick={() => go("research")}>Start research</Button></Empty>}
      <div className="rows">
        {data?.map((row) => { const j = jobs[row.id] ?? row; return (
          <div key={j.id} className={`row-job ${j.status}`}>
            <button type="button" onClick={() => go(`history/${j.id}`)}>
              <b>{j.objective}</b>
              <small>{j.summary ?? j.message ?? STATUS[j.status]}</small>
            </button>
            <span className="mono">{j.stored}/{j.target}</span>
            <span className="state">{STATUS[j.status]}</span>
            <span className="muted">{when(j.created_at)}</span>
            {LIVE.includes(j.status) ? <JobControls job={j} /> : <Button icon="trash" look="quiet" aria-label="Remove from history" onClick={() => void ask({ title: "Remove from history?", text: "The images stay in your library. Only the record of this research is removed.", confirm: "Remove", danger: true }).then<unknown>((ok) => ok && attempt(() => api.del(`/jobs/${j.id}`)).then(reload))} />}
          </div>
        ); })}
      </div>
    </div>
  );
}

function Split({ title, data, label = (k: string) => k }: { title: string; data: Record<string, number>; label?: (k: string) => string }) {
  const rows = Object.entries(data), top = Math.max(1, ...rows.map((r) => r[1]));
  if (!rows.length) return null;
  return <section className="split"><h3>{title}</h3>{rows.map(([k, n]) => <div key={k}><span>{label(k)}</span><i style={{ width: `${(n / top) * 100}%` }} /><b className="mono">{n}</b></div>)}</section>;
}
const REASONS: Record<string, string> = { irrelevant: "Did not match the request", diversity: "Too similar, or too many by one creator", too_small: "Too small", corrupt: "Damaged file", format: "Unsupported format", watermark: "Watermarked preview", low_quality: "Heavily compressed", blank: "Blank or nearly blank", thumbnail: "Only a thumbnail" };

function JobPage({ id }: { id: string }) {
  const { jobs, revision, log, state } = useLive();
  const { attempt } = useShell();
  const live = jobs[id];
  const { data, error, reload } = useData<JobDetail>(`/jobs/${id}`, [revision, live?.status]);
  const { data: old } = useData<LogEntry[]>(`/log?job_id=${id}&limit=300`, [live?.status]);
  if (error) return <div className="screen"><Empty title="This research is gone">{error}</Empty></div>;
  if (!data) return <div className="screen" />;
  const j = live ?? data, r = data.report;
  const named = (s: string) => state?.source_names[s] ?? s;
  const seen = new Set((old ?? []).map((l) => l.id));
  const lines = [...log.filter((l) => l.job_id === id && !seen.has(l.id)).reverse(), ...(old ?? [])].slice(0, 300);
  return (
    <div className="screen">
      <header className="title">
        <div><button type="button" className="crumb" onClick={() => go("history")}>Research history</button><h1>{j.objective}</h1></div>
        <div className="title-tools"><Button icon="images" onClick={() => go("images", { job: id })}>See its images</Button><JobControls job={j} /></div>
      </header>
      <p className="lead">{r && !LIVE.includes(j.status) ? r.summary : `${STATUS[j.status]}: ${j.stored} of ${j.target} saved so far.`}</p>
      <Tally job={j} />
      {r && !LIVE.includes(j.status) && (
        <div className="report">
          <Split title="Folders" data={r.folders} label={(k) => k.split("/").map(words).join(" / ")} />
          <Split title="Sources" data={r.sources} label={named} />
          <Split title="Licences" data={r.licenses} />
          <Split title="Why images were skipped" data={r.rejected_reasons} label={(k) => REASONS[k] ?? k} />
          <section className="split plain"><h3>In short</h3>
            <p>{plural(r.considered, "image")} considered, {plural(r.artists, "named creator")}, {bytes(r.bytes)} saved{r.median_megapixels ? `, typically ${r.median_megapixels} megapixels` : ""}. Took {span(j.elapsed_s)}.</p>
            {r.needs_review > 0 && <p>{plural(r.needs_review, "image")} to review.</p>}
            {Object.entries(r.resting_sources).map(([s, why]) => <p key={s}>{why}.</p>)}
          </section>
        </div>
      )}
      {r && r.failures.length > 0 && (
        <section className="panel"><h2>Failed downloads</h2><Button icon="reload" onClick={() => void attempt(() => api.post(`/queue/retry?job_id=${id}`), "Trying them again").then(reload)}>Try again</Button>
          {r.failures.map((f, i) => <div key={i} className="line"><div><b>{f.title}</b><small>{f.reason}</small></div><span className="muted">{named(f.source)}</span></div>)}</section>
      )}
      {data.queries.some((x) => x.pages) && (
        <section className="panel"><h2>Searches</h2>
          <table><thead><tr><th>Search</th><th>Source</th><th>Found</th><th>Checked</th><th>Saved</th></tr></thead>
            <tbody>{data.queries.filter((x) => x.pages).map((x, i) => <tr key={i}><td>{x.query.replace("Category:", "")}{x.origin === "discovered" && <em> found along the way</em>}</td><td>{named(x.source)}</td><td className="mono">{x.discovered}</td><td className="mono">{x.seen}</td><td className="mono">{x.accepted}</td></tr>)}</tbody></table></section>
      )}
      <section className="panel"><h2>Activity</h2><Log lines={lines} /></section>
    </div>
  );
}

// -- live browser ---------------------------------------------------------------------------------
export function LiveBrowser() {
  const { state, log, jobs } = useLive();
  const { attempt, ask } = useShell();
  const [shot, setShot] = useState(0);
  const { data: b } = useData<NonNullable<typeof state>["browser"]>("/browser", [shot]);
  useEffect(() => { const t = setInterval(() => document.visibilityState === "visible" && setShot((n) => n + 1), 1200); return () => clearInterval(t); }, []);
  const page = b?.pages.at(-1);
  const running = Object.values(jobs).filter((j) => j.status === "running");
  const lines = log.filter((l) => /^(browser|search|source|saved|plan|discover)/.test(l.kind)).slice(-60).reverse();
  const login = async () => {
    const url = await ask({ title: "Sign in to a website", confirm: "Open window", input: { label: "Address", placeholder: "https://" }, text: "A separate browser window opens. You type the password there yourself; Muse never sees or stores it. The site stays signed in for later research. Close the window when you are done." });
    if (url) void attempt(() => api.post("/browser/login", { url: /^https?:/.test(url) ? url : `https://${url}` }), "The sign-in window is open");
  };
  return (
    <div className="screen">
      <header className="title"><h1>Live browser</h1><span className="state">{b?.active ? <><i className="lamp" />{plural(b.active, "page")} open</> : b?.login_open ? "Sign-in window open" : b?.running ? "Idle" : "Closed"}</span>
        <div className="title-tools"><Button icon="globe" onClick={() => void login()}>Sign in to a site</Button></div></header>
      <div className="live">
        <div className="viewport">
          <div className="address"><Icon name="globe" size={14} /><span>{page?.url ?? "No page is open"}</span><b>{page?.action}</b></div>
          {page?.has_frame ? <img src={`/api/browser/frame/${page.id}?t=${page.frame_at}`} alt={`Current view of ${page.title || page.url}`} /> : (
            <div className="dark-frame"><p>{running.length ? "This research is using collection APIs right now, so no page is open." : "When research opens a website, you see the page here as Muse sees it."}</p></div>
          )}
        </div>
        <div className="live-side">
          {running.map((j) => <div key={j.id} className="mini"><b>{j.objective}</b><Bar value={j.progress} tone="live" /><small>{j.now.source ? `${j.now.source}: ${j.now.query?.replace("Category:", "")}` : "Preparing"}</small></div>)}
          <Log lines={lines} />
        </div>
      </div>
    </div>
  );
}
