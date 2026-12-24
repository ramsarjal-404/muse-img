import { useState } from "react";
import { api, bytes, plural, type CustomSite, type Settings as All, type Source } from "../api";
import { useData, useLive } from "../live";
import { go, useRoute } from "../router";
import { Button, Dialog, Field, LazyInput, Toggle, useShell } from "../ui";
import { ModelNotice } from "./Research";

const PARTS: [string, string][] = [["sources", "Sources"], ["limits", "Limits and quality"], ["browser", "Browser"], ["ai", "Image understanding"], ["storage", "Storage and sync"], ["extension", "Extension and assistants"], ["look", "Appearance"]];
type Patch = Record<string, unknown>;

export function SettingsScreen() {
  const { params } = useRoute();
  const { refresh } = useLive();
  const { attempt, say } = useShell();
  const part = params.get("part") ?? "sources";
  const { data, reload } = useData<{ settings: All; credentials: Record<string, boolean>; extension_token: string; extension_folder: string; assistant: string[] }>("/settings");
  const save = async (patch: Patch) => {
    const r = await attempt(() => api.patch<{ restart_needed: boolean }>("/settings", patch));
    if (r?.restart_needed) say("Close and reopen Muse to use the new library folder");
    reload();
    refresh();
  };
  const secret = (name: string, value: string | null) => attempt(() => (value ? api.put(`/credentials/${name}`, { value }) : api.del(`/credentials/${name}`)), value ? "Saved in Windows Credential Manager" : "Removed").then(() => (reload(), refresh()));
  if (!data) return <div className="screen" />;
  const s = data.settings, has = data.credentials;
  return (
    <div className="screen settings">
      <header className="title"><h1>Settings</h1></header>
      <nav aria-label="Settings sections">{PARTS.map(([k, label]) => <button key={k} type="button" aria-current={part === k ? "page" : undefined} onClick={() => go("settings", { part: k })}>{label}</button>)}</nav>
      <div className="settings-body">
        {part === "sources" && <Sources s={s} has={has} save={save} secret={secret} />}
        {part === "limits" && <Limits s={s} save={save} />}
        {part === "browser" && <section className="panel">
          <h2>Browser</h2>
          <Line title="Show the browser window while working" text="Off keeps it in the background. The Live browser screen shows it either way."><Toggle label="Visible browser" on={!s.browser.headless} onChange={(v) => void save({ browser: { headless: !v } })} /></Line>
          <Line title="Live pictures" text="Sends small snapshots of the open page to the Live browser screen"><Toggle label="Live pictures" on={s.browser.live_frames} onChange={(v) => void save({ browser: { live_frames: v } })} /></Line>
          <Line title="Browser to use"><select aria-label="Browser" value={s.browser.channel} onChange={(e) => void save({ browser: { channel: e.target.value } })}><option value="chromium">Built-in Chromium</option><option value="msedge">Microsoft Edge</option><option value="chrome">Google Chrome</option></select></Line>
          <Num label="Scroll steps per page" value={s.browser.max_scrolls} onSave={(v) => save({ browser: { max_scrolls: v } })} />
          <Num label="Give up on a page after" unit="seconds" value={s.browser.page_timeout_s} onSave={(v) => save({ browser: { page_timeout_s: v } })} />
          <p className="hint">Muse uses its own browser profile, separate from your everyday browser. Sign-ins stay in that profile and are never copied, shown or synchronised.</p>
        </section>}
        {part === "ai" && <Ai s={s} save={save} />}
        {part === "storage" && <Storage s={s} has={has} save={save} secret={secret} />}
        {part === "extension" && <Extension token={data.extension_token} folder={data.extension_folder} assistant={data.assistant} />}
        {part === "look" && <section className="panel"><h2>Appearance</h2><div className="modes" role="radiogroup" aria-label="Theme">{([["system", "Follow Windows", "Changes with the system setting"], ["dark", "Darkroom", "Neutral dark grey"], ["light", "Light table", "Neutral light grey"]] as const).map(([k, n, t]) => <button key={k} type="button" role="radio" aria-checked={s.theme === k} onClick={() => void save({ theme: k })}><b>{n}</b><span>{t}</span></button>)}</div>
          <p className="hint">Both themes use greys without a tint, so colours in your images look the way they are.</p></section>}
      </div>
    </div>
  );
}

function Line({ title, text, children }: { title: string; text?: string; children: React.ReactNode }) {
  return <div className="line"><div><b>{title}</b>{text && <small>{text}</small>}</div>{children}</div>;
}
function Num({ label, unit, value, onSave, step, hint }: { label: string; unit?: string; value: number; onSave: (v: number) => Promise<void>; step?: number; hint?: string }) {
  return <Line title={label} text={hint}><span className="num"><LazyInput type="number" step={step ?? 1} aria-label={label} value={value} onSave={(v) => v !== "" && !Number.isNaN(Number(v)) && void onSave(Number(v))} />{unit && <span>{unit}</span>}</span></Line>;
}
function Key({ name, label, has, secret, hint }: { name: string; label: string; has: boolean; secret: (n: string, v: string | null) => Promise<unknown>; hint?: React.ReactNode }) {
  const [v, setV] = useState("");
  return <Field label={label} hint={hint}>{(id) => has ? <><span className="muted">Saved</span><Button onClick={() => void secret(name, null)}>Remove</Button></> : <><input id={id} type="password" autoComplete="off" value={v} onChange={(e) => setV(e.target.value)} /><Button disabled={v.length < 4} onClick={() => void secret(name, v).then(() => setV(""))}>Save</Button></>}</Field>;
}

const KEY_HELP: Record<string, [string, string]> = { unsplash: ["https://unsplash.com/oauth/applications", "Unsplash access key"], pexels: ["https://www.pexels.com/api/key/", "Pexels API key"] };

function Sources({ s, has, save, secret }: { s: All; has: Record<string, boolean>; save: (p: Patch) => Promise<void>; secret: (n: string, v: string | null) => Promise<unknown> }) {
  const { state } = useLive();
  const { ask } = useShell();
  const list = useData<Source[]>("/sources", [state?.settings.sources, state?.settings.custom_sites, has]).data ?? [];
  const [site, setSite] = useState<CustomSite | null>(null);
  const setMode = async (x: Source, mode: string) => {
    if (mode === "download" && ["behance", "dribbble"].includes(x.name)) {
      const ok = await ask({ title: `Save files from ${x.label}?`, text: `${x.label}’s terms restrict automated downloads. Turn this on only if you hold permission for what you collect, for example your own portfolio.`, confirm: "I have permission" });
      if (!ok) return;
    }
    void save({ sources: { [x.name]: { mode } } });
  };
  return <>
    <section className="panel">
      <h2>Where Muse looks</h2>
      {list.filter((x) => !x.custom).map((x) => (
        <div key={x.name} className="source">
          <Line title={x.label} text={x.enabled ? (x.resting_s > 0 ? `Daily limit reached. Back in ${Math.ceil(x.resting_s / 3600)} h` : x.status) : "Off"}>
            <span className="mono muted">{plural(x.images, "image")}</span>
            {x.enabled && <select aria-label={`What to keep from ${x.label}`} value={x.mode} onChange={(e) => void setMode(x, e.target.value)}><option value="download">Save files</option><option value="reference">Keep links only</option></select>}
            <Toggle label={x.label} on={x.enabled} onChange={(v) => void save({ sources: { [x.name]: { enabled: v } } })} />
          </Line>
          <p className="hint">{x.policy}</p>
          {x.needs_key && x.enabled && KEY_HELP[x.name] && <Key name={x.needs_key} label={KEY_HELP[x.name]![1]} has={!!has[x.needs_key]} secret={secret} hint={<>Free from <a href={KEY_HELP[x.name]![0]} target="_blank" rel="noreferrer noopener">{x.label}</a></>} />}
          {x.name === "openverse" && x.enabled && <details><summary>Raise the daily limit</summary><p className="hint">Without an account Openverse allows only a few searches a day. <a href="https://docs.openverse.org/api/index.html" target="_blank" rel="noreferrer noopener">Register for free</a> and enter both values.</p>
            <Key name="openverse_client_id" label="Client ID" has={!!has.openverse_client_id} secret={secret} /><Key name="openverse_client_secret" label="Client secret" has={!!has.openverse_client_secret} secret={secret} /></details>}
        </div>
      ))}
    </section>
    <section className="panel">
      <h2>Your websites</h2>
      <p className="hint">Portfolios and galleries you want searched. Muse follows each site’s robots.txt and never gets around sign-ins, paywalls or download blocks.</p>
      {s.custom_sites.map((c) => <Line key={c.id} title={c.name} text={`${c.url}. ${c.mode === "download" ? "Saves files" : "Keeps links only"}`}><Button onClick={() => setSite(c)}>Edit</Button><Toggle label={c.name} on={c.enabled} onChange={(v) => void save({ custom_sites: s.custom_sites.map((o) => (o.id === c.id ? { ...o, enabled: v } : o)) })} /></Line>)}
      <Button icon="plus" onClick={() => setSite({ id: "", name: "", url: "https://", search_url: "", mode: "reference", license: "Unknown", license_url: "", permission_note: "", max_pages: 12, enabled: true, allow_local: false })}>Add a website</Button>
    </section>
    {site && <SiteForm site={site} close={() => setSite(null)} remove={() => (setSite(null), void save({ custom_sites: s.custom_sites.filter((o) => o.id !== site.id) }))}
      done={(c) => (setSite(null), void save({ custom_sites: c.id ? s.custom_sites.map((o) => (o.id === c.id ? c : o)) : [...s.custom_sites, { ...c, id: `site-${Date.now().toString(36)}` }] }))} />}
  </>;
}

function SiteForm({ site, close, done, remove }: { site: CustomSite; close: () => void; done: (c: CustomSite) => void; remove: () => void }) {
  const [c, set] = useState(site);
  const text = (k: "name" | "url" | "search_url" | "license" | "permission_note", label: string, hint?: string, placeholder?: string) => <Field label={label} hint={hint}>{(id) => <input id={id} value={c[k]} placeholder={placeholder} onChange={(e) => set({ ...c, [k]: e.target.value })} />}</Field>;
  return (
    <Dialog title={site.id ? "Edit website" : "Add a website"} onClose={close}>
      <form onSubmit={(e) => (e.preventDefault(), done(c))}>
        {text("name", "Name")}
        {text("url", "Address")}
        {text("search_url", "Search address", "Optional. Put {query} where the search words go. Without it Muse browses from the address above.", "https://example.org/search?q={query}")}
        <Field label="What to keep">{(id) => <select id={id} value={c.mode} onChange={(e) => set({ ...c, mode: e.target.value as CustomSite["mode"] })}><option value="reference">Links and creators only</option><option value="download">Image files. I have permission to save them</option></select>}</Field>
        {c.mode === "download" && <>{text("license", "Licence of the images", "For example CC BY 4.0. Leave Unknown if you are not sure; the files then never go to GitHub.")}{text("permission_note", "Your permission", undefined, "My own portfolio")}</>}
        <Field label="Pages per search">{(id) => <input id={id} type="number" min={1} max={200} value={c.max_pages} onChange={(e) => set({ ...c, max_pages: Number(e.target.value) || 1 })} />}</Field>
        <footer>{site.id && <Button look="danger" onClick={remove}>Remove</Button>}<Button onClick={close}>Cancel</Button><Button type="submit" look="solid" disabled={!c.name.trim() || !/^https?:\/\/.+\..+|^http:\/\/(127|localhost)/.test(c.url)}>Save</Button></footer>
      </form>
    </Dialog>
  );
}

function Limits({ s, save }: { s: All; save: (p: Patch) => Promise<void> }) {
  const l = (k: string) => (v: number) => save({ limits: { [k]: v } }), q = (k: string) => (v: number) => save({ quality: { [k]: v } });
  return <>
    <section className="panel"><h2>Limits</h2>
      <Num label="Images per research job" hint="Used when the request names no number" value={s.limits.default_target!} onSave={l("default_target")} />
      <Num label="Longest run" unit="minutes" value={s.limits.max_runtime_minutes!} onSave={l("max_runtime_minutes")} />
      <Num label="Jobs at the same time" value={s.limits.concurrent_jobs!} onSave={l("concurrent_jobs")} />
      <Num label="Downloads at the same time, per job" value={s.limits.downloads_per_job!} onSave={l("downloads_per_job")} />
      <Num label="Pause between requests to one website" unit="seconds" step={0.1} value={s.limits.host_interval_s!} onSave={l("host_interval_s")} />
      <Num label="Largest file" unit="MB" value={s.limits.max_file_mb!} onSave={l("max_file_mb")} />
      <Num label="Largest library" unit="GB" value={s.limits.max_storage_gb!} onSave={l("max_storage_gb")} />
      <Num label="Always leave free on the disk" unit="GB" value={s.limits.min_free_disk_gb!} onSave={l("min_free_disk_gb")} />
    </section>
    <section className="panel"><h2>Quality</h2>
      <Num label="Shortest long side" unit="pixels" value={s.quality.min_long_edge!} onSave={q("min_long_edge")} />
      <Num label="Shortest short side" unit="pixels" value={s.quality.min_short_edge!} onSave={q("min_short_edge")} />
      <Num label="How closely an image must match" step={0.05} hint="0 accepts anything, 1 almost nothing. 0.3 works well" value={s.quality.min_relevance!} onSave={q("min_relevance")} />
      <Num label="Largest share by one creator" step={0.05} hint="0.2 means one image in five" value={s.quality.max_share_per_artist!} onSave={q("max_share_per_artist")} />
      <Num label="Treat as duplicate from" step={0.005} hint="Similarity between 0.8 and 1" value={s.quality.embedding_duplicate!} onSave={q("embedding_duplicate")} />
      <Line title="Skip watermarked stock previews"><Toggle label="Skip watermarked previews" on={s.quality.reject_watermarks} onChange={(v) => void save({ quality: { reject_watermarks: v } })} /></Line>
    </section>
  </>;
}

function Ai({ s, save }: { s: All; save: (p: Patch) => Promise<void> }) {
  const { state } = useLive();
  const o = useData<{ running: boolean; ready: boolean; models: string[] }>("/ollama", [s.ai.ollama_url, s.ai.ollama_model]).data;
  return <>
    <section className="panel"><h2>Vision model</h2>
      {state?.model.installed ? <Line title="SigLIP" text="Sorts, describes and compares images on this computer. Nothing is uploaded."><span className="muted">Ready</span></Line> : <ModelNotice />}
      <Num label="Ask me to review below" step={0.05} hint="Images with a lower confidence go to To review" value={s.ai.review_threshold} onSave={(v) => save({ ai: { review_threshold: v } })} />
      <Num label="Images needed for a new folder" hint="Muse creates a folder when this many share a style no folder covers" value={s.ai.emergent_min_images} onSave={(v) => save({ ai: { emergent_min_images: v } })} />
      <Num label="Processor threads" value={s.ai.threads} onSave={(v) => save({ ai: { threads: v } })} />
    </section>
    <section className="panel"><h2>Written descriptions</h2>
      <Line title="Use Ollama for fuller descriptions" text={o ? (o.ready ? "Ollama is ready" : o.running ? `Ollama runs, but ${s.ai.ollama_model} is not installed. Run: ollama pull ${s.ai.ollama_model}` : "Ollama is not running. It is optional and free from ollama.com") : "Checking"}><Toggle label="Use Ollama" on={s.ai.ollama_enabled} onChange={(v) => void save({ ai: { ollama_enabled: v } })} /></Line>
      <Field label="Model" hint="Runs after research, one image at a time. moondream is the smallest; expect it to be slow without a graphics card.">{(id) => <LazyInput id={id} value={s.ai.ollama_model} onSave={(v) => void save({ ai: { ollama_model: v } })} />}</Field>
      <Field label="Address">{(id) => <LazyInput id={id} value={s.ai.ollama_url} onSave={(v) => void save({ ai: { ollama_url: v } })} />}</Field>
    </section>
  </>;
}

function Storage({ s, has, save, secret }: { s: All; has: Record<string, boolean>; save: (p: Patch) => Promise<void>; secret: (n: string, v: string | null) => Promise<unknown> }) {
  const { state } = useLive();
  const st = s.object_store;
  const f = (k: keyof All["object_store"], label: string, hint?: string, placeholder?: string) => <Field label={label} hint={hint}>{(id) => <LazyInput id={id} value={st[k]} placeholder={placeholder} onSave={(v) => void save({ object_store: { [k]: v } })} />}</Field>;
  return <>
    <section className="panel"><h2>Library folder</h2>
      <Field label="Location" hint={`${bytes(state?.usage.bytes ?? 0)} used, ${bytes(state?.usage.free_bytes ?? 0)} free. Changing this opens another library at the next start; it does not move files.`}>{(id) => <LazyInput id={id} value={s.library_path} onSave={(v) => void save({ library_path: v })} />}</Field></section>
    <section className="panel"><h2>Other git host</h2>
      <Field label="Repository address" hint="Any git address this computer can already push to. Used instead of GitHub when filled in.">{(id) => <LazyInput id={id} value={s.github.remote_url} placeholder="git@example.org:me/library.git" onSave={(v) => void save({ github: { remote_url: v } })} />}</Field>
      <Field label="Branch">{(id) => <LazyInput id={id} value={s.github.branch} onSave={(v) => void save({ github: { branch: v } })} />}</Field>
      <Field label="Commit name">{(id) => <LazyInput id={id} value={s.github.author_name} onSave={(v) => void save({ github: { author_name: v } })} />}</Field>
      <Field label="Commit email" hint="Shown in the repository’s history">{(id) => <LazyInput id={id} value={s.github.author_email} onSave={(v) => void save({ github: { author_email: v } })} />}</Field>
      <Field label="GitHub OAuth client ID" hint="Optional. Lets you sign in to GitHub with a code instead of a token.">{(id) => <LazyInput id={id} value={s.github.oauth_client_id} onSave={(v) => void save({ github: { oauth_client_id: v } })} />}</Field></section>
    <section className="panel"><h2>Store originals elsewhere</h2>
      <p className="hint">GitHub is not made for tens of gigabytes of images. Send originals to a folder or an S3-compatible store, and GitHub keeps the searchable index. Only images that may be shared are sent.</p>
      <Field label="Store">{(id) => <select id={id} value={st.kind} onChange={(e) => void save({ object_store: { kind: e.target.value } })}><option value="none">Not used</option><option value="folder">A folder or network drive</option><option value="s3">S3, R2, B2 or MinIO</option></select>}</Field>
      {st.kind === "folder" && f("folder", "Folder", undefined, "E:\\Muse-Originals")}
      {st.kind === "s3" && <>{f("endpoint", "Endpoint", undefined, "https://…")}{f("region", "Region")}{f("bucket", "Bucket")}{f("prefix", "Folder inside the bucket")}<Key name="s3_access_key" label="Access key" has={!!has.s3_access_key} secret={secret} /><Key name="s3_secret_key" label="Secret key" has={!!has.s3_secret_key} secret={secret} /></>}
    </section>
  </>;
}

function Extension({ token, folder, assistant }: { token: string; folder: string; assistant: string[] }) {
  const { say } = useShell();
  const [show, setShow] = useState(false);
  const setup = JSON.stringify({ mcpServers: { muse: { command: assistant[0], args: assistant.slice(1) } } }, null, 2);
  const copy = (t: string) => void navigator.clipboard.writeText(t).then(() => say("Copied"));
  return <>
    <section className="panel"><h2>Chrome extension</h2>
      <p>Save an image you are looking at with a right click. In Chrome, open <b>chrome://extensions</b>, turn on Developer mode, choose Load unpacked and pick this folder:</p>
      <Field label="Extension folder" hint={/^Mac/.test(navigator.platform) ? "In the file window, press Cmd+Shift+G and paste this." : undefined}>{(id) => <><input id={id} readOnly value={folder} className="mono" /><Button onClick={() => copy(folder)}>Copy</Button></>}</Field>
      <Field label="Pairing code" hint="Paste it into the extension once. It only allows adding images.">{(id) => <><input id={id} readOnly type={show ? "text" : "password"} value={token} className="mono" /><Button onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</Button><Button onClick={() => copy(token)}>Copy</Button></>}</Field></section>
    <section className="panel"><h2>Claude Code, Cursor and other assistants</h2>
      <p>Muse has an MCP server, so an assistant can search your references, look at them and start research. Claude Code finds it by itself when opened in the Muse project folder. Elsewhere, add:</p>
      <pre className="mono">{setup}</pre><Button onClick={() => copy(setup)}>Copy</Button></section>
  </>;
}
