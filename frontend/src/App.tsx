import { useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import { bytes, plural, words, type Category } from "./api";
import { DRAG, useDesk, useDrop } from "./desk";
import { Inspector } from "./Inspector";
import { Lightbox } from "./Lightbox";
import { useLive } from "./live";
import { go, useRoute } from "./router";
import { Collections, Explorer } from "./screens/Explorer";
import { Images } from "./screens/Images";
import { History, LIVE, LiveBrowser, Research } from "./screens/Research";
import { SettingsScreen } from "./screens/Settings";
import { Duplicates, GitHub, Queue } from "./screens/Upkeep";
import { Bar, Button, Icon } from "./ui";

const IMAGE_SCREENS = ["images", "category", "collection", "favourites", "review", "trash", "matches"];

export function App() {
  const { screen } = useRoute();
  const { state, connected } = useLive();
  const { focus, setFocus, importFiles, stage } = useDesk();
  const [dropping, setDropping] = useState(false);
  const theme = state?.settings.theme ?? "system";
  useEffect(() => { if (theme === "system") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => { if (!IMAGE_SCREENS.includes(screen) && screen !== "queue" && screen !== "duplicates") setFocus(null); }, [screen, setFocus]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement).closest?.("input, textarea, select, [contenteditable]");
      if ((e.key === "/" && !typing) || (e.key === "k" && (e.ctrlKey || e.metaKey))) (e.preventDefault(), document.getElementById("search")?.focus());
      if (e.key === "Escape" && !typing && !document.querySelector("dialog[open]")) setFocus(null);
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, [setFocus]);

  const files = (e: DragEvent) => e.dataTransfer.types.includes("Files") && !e.dataTransfer.types.includes(DRAG);
  const view = IMAGE_SCREENS.includes(screen) ? <Images /> : ({ research: <Research />, categories: <Explorer />, collections: <Collections />, live: <LiveBrowser />, queue: <Queue />, history: <History />,
    duplicates: <Duplicates />, github: <GitHub />, settings: <SettingsScreen /> } as Record<string, ReactNode>)[screen] ?? <Research />;
  return (
    <div className={`app ${focus ? "with-inspector" : ""}`} inert={stage ? true : undefined}
      onDragOver={(e) => files(e) && (e.preventDefault(), setDropping(true))} onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node) && setDropping(false)}
      onDrop={(e) => { setDropping(false); if (files(e)) (e.preventDefault(), void importFiles([...e.dataTransfer.files])); }}>
      <Side />
      <main>
        <TopBar />
        {!connected && state && <p className="offline" role="alert">Muse stopped responding. Trying to reconnect.</p>}
        {state || connected ? view : <div className="screen boot"><h1>Muse</h1><p>Opening your library</p></div>}
      </main>
      {focus && <Inspector id={focus} />}
      {dropping && <div className="dropping"><p>Drop to add to your library</p></div>}
      <div id="drag-ghost" aria-hidden="true" />
    </div>
  );
}

export function Overlay() {
  return <Lightbox />;
}

function Item({ to, icon, label, count, alert, children }: { to: string; icon: string; label: string; count?: number; alert?: boolean; children?: ReactNode }) {
  const { screen } = useRoute();
  return (
    <button type="button" className="nav-item" aria-current={screen === to ? "page" : undefined} onClick={() => go(to)}>
      <Icon name={icon} /><span>{label}</span>{children}{!!count && <small className={`mono ${alert ? "alert" : ""}`}>{count > 9999 ? "9999+" : count}</small>}
    </button>
  );
}

function CategoryItem({ c, depth, open, toggle }: { c: Category; depth: number; open?: boolean; toggle?: () => void }) {
  const { screen, id } = useRoute();
  const { batch } = useDesk();
  const drop = useDrop((ids) => void batch(ids, "move", { category_id: c.id }, `Moved to ${words(c.name)}`));
  const kids = c.children.some((k) => k.count);
  return (
    <div className="tree-item" style={{ paddingLeft: depth * 14 }} {...drop}>
      {depth === 0 && <button type="button" className={`twist ${open ? "open" : ""}`} aria-label={`${open ? "Hide" : "Show"} subfolders of ${words(c.name)}`} aria-expanded={open} style={{ visibility: kids ? "visible" : "hidden" }} onClick={toggle}><Icon name="right" size={13} /></button>}
      <button type="button" className="tree-name" aria-current={screen === "category" && id === String(c.id ?? "none") ? "page" : undefined} onClick={() => go(`category/${c.id ?? "none"}`)}><span>{words(c.name)}</span><small className="mono">{depth ? c.count : c.total}</small></button>
    </div>
  );
}

function Side() {
  const { state, jobs } = useLive();
  const { categories, collections } = useDesk();
  const [open, setOpen] = useState<Set<string>>(() => new Set(["Illustrations", "Photography"]));
  const c = state?.counts;
  const active = Object.values(jobs).filter((j) => LIVE.includes(j.status));
  const running = active.filter((j) => j.status === "running");
  const used = categories.filter((r) => r.total > 0);
  const flip = (n: string) => setOpen((o) => { const next = new Set(o); if (!next.delete(n)) next.add(n); return next; });
  return (
    <aside className="side">
      <button type="button" className="mark" onClick={() => go("research")} aria-label="Muse, go to research">Muse</button>
      <nav aria-label="Main">
        <Item to="research" icon="compass" label="Research">{running.length > 0 && <i className="lamp" />}</Item>
        <Item to="live" icon="eye" label="Live browser">{!!state?.browser.active && <i className="lamp" />}</Item>
        <Item to="queue" icon="tray" label="Queue" count={active.reduce((s, j) => s + j.waiting + j.active, 0)} />
        <Item to="history" icon="clock" label="History" />
        <h2>Library</h2>
        <Item to="images" icon="images" label="All images" count={c?.images} />
        <Item to="favourites" icon="heart" label="Favourites" count={c?.favourites} />
        <Item to="review" icon="flag" label="To review" count={c?.review} alert />
        <Item to="collections" icon="stack" label="Collections" count={collections.length} />
        <Item to="categories" icon="folder" label="Categories" />
        <div className="tree">
          {used.map((r) => <div key={r.id ?? "none"}><CategoryItem c={r} depth={0} open={open.has(r.name)} toggle={() => flip(r.name)} />{open.has(r.name) && r.children.filter((k) => k.count).map((k) => <CategoryItem key={k.id} c={k} depth={1.6} />)}</div>)}
        </div>
        <h2>Upkeep</h2>
        <Item to="duplicates" icon="copies" label="Duplicates" />
        <Item to="github" icon="branch" label="GitHub" count={state?.sync.configured ? state.sync.pending : 0} alert={!!state?.sync.conflict} >{state?.sync.running && <i className="lamp" />}</Item>
        <Item to="trash" icon="trash" label="Bin" count={c?.trash} />
        <Item to="settings" icon="gear" label="Settings" />
      </nav>
      {running[0] && <button type="button" className="side-job" onClick={() => go(`history/${running[0]!.id}`)}><b>{running[0].objective}</b><Bar value={running[0].progress} tone="live" /><small className="mono">{running[0].stored}/{running[0].target} saved</small></button>}
      {state && <p className="side-foot mono" title={state.library}>{bytes(state.usage.bytes)} used, {bytes(state.usage.free_bytes)} free</p>}
    </aside>
  );
}

function TopBar() {
  const route = useRoute();
  const { findLike } = useDesk();
  const { state } = useLive();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const q = route.params.get("q") ?? "";
  useEffect(() => setText(q), [q]);
  const like = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    if (await findLike(f)) go("matches");
    setBusy(false);
  };
  return (
    <div className="top">
      <form role="search" className={busy ? "busy" : ""} onSubmit={(e) => (e.preventDefault(), text.trim() ? go("images", { q: text.trim() }) : go("images"))}
        onDragOver={(e) => e.dataTransfer.types.includes("Files") && (e.preventDefault(), e.stopPropagation())}
        onDrop={(e) => { if (e.dataTransfer.files[0]) (e.preventDefault(), e.stopPropagation(), void like(e.dataTransfer.files[0])); }}
        onPaste={(e) => { const f = [...e.clipboardData.files][0]; if (f) (e.preventDefault(), void like(f)); }}>
        <Icon name="search" />
        <input id="search" type="search" value={text} onChange={(e) => setText(e.target.value)} aria-label="Search the library" placeholder={state?.counts.images ? `Search ${plural(state.counts.images, "image")}: warm editorial scenes with grain` : "Search your library"} />
        <Button icon="camera" look="quiet" aria-label="Search with an image" title="Search with an image. You can also drop or paste one here" busy={busy} onClick={() => file.current?.click()} />
        <input ref={file} type="file" accept="image/*" hidden onChange={(e) => (void like(e.target.files?.[0]), (e.target.value = ""))} />
      </form>
    </div>
  );
}
