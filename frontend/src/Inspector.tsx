import { useEffect, useState } from "react";
import { api, bytes, original, plural, safeUrl, thumb, when, words, type Asset, type AssetDetail } from "./api";
import { flat, useDesk } from "./desk";
import { useData, useLive } from "./live";
import { go } from "./router";
import { Button, Icon, Menu, useShell } from "./ui";

const KINDS: [string, string][] = [["style", "Style"], ["technique", "Technique"], ["subject", "Subject"], ["mood", "Mood"], ["lighting", "Lighting"], ["texture", "Texture"],
  ["typography", "Typography"], ["design", "Design"], ["culture", "Influence"], ["use_case", "Good for"]];

export function Inspector({ id }: { id: string }) {
  const { revision, refresh, state } = useLive();
  const { categories, collections, setFocus, setStage, batch, newCollection } = useDesk();
  const { attempt, say } = useShell();
  const { data: a, error, setData } = useData<AssetDetail>(`/assets/${id}`, [revision]);
  const { data: like } = useData<Asset[]>(`/assets/${id}/similar?limit=9`);
  const [note, setNote] = useState("");
  useEffect(() => setNote(a?.note ?? ""), [a?.id, a?.note]);
  if (error) return <aside className="inspector"><p className="pad">{error}</p></aside>;
  if (!a) return <aside className="inspector" aria-busy="true" />;

  const save = async (patch: Record<string, unknown>) => {
    const next = await attempt(() => api.patch<AssetDetail>(`/assets/${a.id}`, patch));
    if (next) (setData(next), refresh());
  };
  const source = safeUrl(a.source_url), from = state?.source_names[a.source_platform] ?? a.source_platform;
  return (
    <aside className="inspector" aria-label="Image details">
      <button type="button" className="inspector-print" onClick={() => setStage({ items: [a], at: 0 })} aria-label="Open full-screen preview">
        <img src={thumb(a.id)} alt={a.title} style={{ aspectRatio: `${a.width}/${a.height}` }} />
        <span><Icon name="expand" size={15} /></span>
      </button>
      <div className="inspector-tools">
        <Button icon="heart" look="quiet" className={a.favourite ? "on" : ""} aria-label="Favourite" aria-pressed={a.favourite} onClick={() => void batch([a.id], a.favourite ? "unfavourite" : "favourite")} />
        <Button icon="folder" look="quiet" aria-label="Show file in its folder" onClick={() => void attempt(() => api.post(`/assets/${a.id}/show`))} />
        <Menu label="Add to collection" icon="stack" items={[...collections.filter((c) => !c.rule).map((c) => ({ label: c.name, run: () => void batch([a.id], "collect", { collection_id: c.id }, `Added to ${c.name}`) })), null, { label: "New collection…", run: () => void newCollection([a.id]) }]} />
        <Menu label="More actions" items={[
          { label: "Open in the default app", run: () => void attempt(() => api.post(`/assets/${a.id}/show?how=open`)) },
          { label: "Copy file path", run: () => void navigator.clipboard.writeText(a.file).then(() => say("Path copied")) },
          { label: "Analyse again", run: () => void batch([a.id], "reanalyse", {}, "Analysed again") }, null,
          { label: "Move to bin", danger: true, run: () => void batch([a.id], "trash") }]} />
        <Button icon="close" look="quiet" aria-label="Close details" className="push" onClick={() => setFocus(null)} />
      </div>

      <div className="inspector-body">
        <h2 className="editable" contentEditable suppressContentEditableWarning spellCheck={false} role="textbox" aria-label="Title" key={a.id + a.title}
          onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), e.currentTarget.blur())}
          onBlur={(e) => { const t = e.currentTarget.textContent?.trim(); if (t && t !== a.title) void save({ title: t }); else e.currentTarget.textContent = a.title; }}>{a.title}</h2>
        <p className="credit">
          {a.artist ? (safeUrl(a.artist_url) ? <a href={safeUrl(a.artist_url)} target="_blank" rel="noreferrer noopener">{a.artist}</a> : a.artist) : <em>Creator not stated by the source</em>}
        </p>
        {a.needs_review && (
          <div className="flagged">
            <p>{a.review_reason ?? "Muse is unsure about this image"}</p>
            <Button icon="check" onClick={() => void batch([a.id], "approve")}>Looks right</Button>
          </div>
        )}
        <div className="palette" role="list" aria-label="Palette">
          {a.palette.map((c) => <button key={c.hex} type="button" role="listitem" style={{ background: c.hex, flexGrow: Math.max(0.06, c.share) }} title={`${c.hex}, ${Math.round(c.share * 100)}%. Find images with this colour`} aria-label={`Find images with ${c.hex}`} onClick={() => go("images", { colors: c.hex })} />)}
        </div>
        {a.description && <p className="description">{a.description}</p>}

        <dl className="facts">
          <dt>Folder</dt>
          <dd>
            <select aria-label="Folder" value={a.category_id ?? ""} onChange={(e) => void save({ category_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Unclassified</option>
              {flat(categories).map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
            </select>
            {a.also_in.length > 0 && <small>Also fits {a.also_in.map((o) => words(o.path.split("/").at(-1)!)).join(", ")}</small>}
          </dd>
          {a.classification_confidence !== null && <><dt>Confidence</dt><dd className="mono">{Math.round(a.classification_confidence * 100)}%</dd></>}
          {KINDS.map(([k, label]) => a.tags[k]?.length ? (
            <div key={k} className="row"><dt>{label}</dt><dd className="chips">{a.tags[k].map((v) => <button key={v} type="button" onClick={() => go("images", { tags: `${k}:${v}` })}>{v}</button>)}</dd></div>
          ) : null)}
          <dt>Composition</dt><dd>{a.composition}, {String(a.measurements.complexity ?? "").toLowerCase()} detail</dd>
        </dl>

        <h3>Source and rights</h3>
        <dl className="facts">
          <dt>From</dt><dd>{source ? <a href={source} target="_blank" rel="noreferrer noopener">{from}</a> : from}</dd>
          <dt>Licence</dt><dd>{safeUrl(a.license_url) ? <a href={safeUrl(a.license_url)} target="_blank" rel="noreferrer noopener">{a.license}</a> : a.license}{a.license_source && <small>{a.license_source}</small>}</dd>
          {a.attribution && <><dt>Credit line</dt><dd>{a.attribution}</dd></>}
          <dt>GitHub</dt>
          <dd>
            <select aria-label="GitHub permission" value={a.sync_override === null ? "" : a.sync_override ? "yes" : "no"} onChange={(e) => void batch([a.id], e.target.value === "" ? "auto_sync" : e.target.value === "yes" ? "allow_sync" : "deny_sync")}>
              <option value="">{a.sync_override === null ? `By licence: ${a.github_sync_allowed ? "file may be shared" : "details only"}` : "Decide by licence"}</option>
              <option value="yes">I have permission to share the file</option>
              <option value="no">Never share the file</option>
            </select>
          </dd>
        </dl>

        <h3>File</h3>
        <dl className="facts mono">
          <dt>Size</dt><dd>{a.width} × {a.height}</dd>
          <dt>Format</dt><dd>{a.format}, {bytes(a.file_size)}</dd>
          <dt>Added</dt><dd>{when(a.collected_at)}</dd>
          <dt>Path</dt><dd className="path">{a.local_path}</dd>
        </dl>
        <a className="quiet-link" href={`${original(a.id)}?download=true`}>Download a copy</a>

        <h3><label htmlFor="note">Notes</label></h3>
        <textarea id="note" rows={3} value={note} placeholder="Why did you keep this one?" onChange={(e) => setNote(e.target.value)} onBlur={() => note !== (a.note ?? "") && void save({ note })} />

        {like && like.length > 0 && (
          <>
            <h3>Similar images</h3>
            <div className="contact">{like.map((s) => <button key={s.id} type="button" onClick={() => setFocus(s.id)} title={s.title} aria-label={s.title}><img src={thumb(s.id)} alt="" loading="lazy" /></button>)}</div>
          </>
        )}
        {a.collections.length > 0 && <p className="hint">In {plural(a.collections.length, "collection")}: {a.collections.map((c) => c.name).join(", ")}</p>}
      </div>
    </aside>
  );
}
