import { api, plural, thumb, words, type Category, type Collection } from "../api";
import { useDesk, useDrop } from "../desk";
import { useLive } from "../live";
import { go } from "../router";
import { Button, Empty, useShell } from "../ui";

function Covers({ ids }: { ids: string[] }) {
  return <div className={`covers n${Math.min(4, ids.length)}`}>{ids.slice(0, 4).map((id) => <img key={id} src={thumb(id)} alt="" loading="lazy" />)}</div>;
}

function Folder({ c, root }: { c: Category; root: string }) {
  const { batch } = useDesk();
  const drop = useDrop((ids) => void batch(ids, "move", { category_id: c.id }, `Moved to ${words(c.name)}`));
  return (
    <button type="button" className="folder" {...drop} onClick={() => go(`category/${c.id ?? "none"}`)}>
      <Covers ids={c.covers} />
      <b>{words(c.name)}</b>
      <span className="mono">{c.count}{c.virtual ? ` +${c.virtual}` : ""}</span>
      {c.origin === "discovered" && <em title={`Muse created this folder inside ${root}`}>New find</em>}
    </button>
  );
}

export function Explorer() {
  const { categories } = useDesk();
  const { ask, attempt } = useShell();
  const { refresh } = useLive();
  const used = categories.filter((r) => r.total > 0), idle = categories.filter((r) => r.total === 0 && r.id !== null);
  const add = async () => {
    const name = await ask({ title: "New folder", confirm: "Create", input: { label: "Name", placeholder: "Packaging" }, text: "Muse will also sort matching images into it by itself." });
    if (name && (await attempt(() => api.post("/categories", { name }), "Folder created"))) refresh();
  };
  return (
    <div className="screen">
      <header className="title"><h1>Categories</h1><div className="title-tools"><Button icon="plus" onClick={() => void add()}>New folder</Button></div></header>
      {!used.length && <Empty title="No folders in use yet"><p>Folders appear as images arrive. Muse adds new ones when several images share a style no folder covers.</p></Empty>}
      {used.map((r) => (
        <section key={r.id ?? "none"} className="shelf">
          <button type="button" className="shelf-title" onClick={() => go(`category/${r.id ?? "none"}`)}><h2>{words(r.name)}</h2><span className="mono">{r.total}</span></button>
          <div className="folders">
            {r.children.filter((c) => c.count || c.virtual).map((c) => <Folder key={c.id} c={c} root={words(r.name)} />)}
            {r.count > 0 && <Folder c={{ ...r, name: r.children.length ? "Not yet sorted further" : r.name, virtual: 0 }} root="" />}
          </div>
        </section>
      ))}
      {idle.length > 0 && <section className="shelf idle"><h3>Waiting for their first image</h3><p>{idle.map((r) => <button key={r.id} type="button" className="chip" onClick={() => go(`category/${r.id}`)}>{words(r.name)}</button>)}</p></section>}
    </div>
  );
}

const PRESETS: { name: string; path: string; params?: Record<string, string>; text: string }[] = [
  { name: "Favourites", path: "favourites", text: "Everything you marked with a heart" },
  { name: "To review", path: "review", text: "Images Muse was unsure about" },
  { name: "Best quality", path: "images", params: { sort: "quality" }, text: "Sharpest and largest first" },
];

export function Collections() {
  const { collections, newCollection } = useDesk();
  return (
    <div className="screen">
      <header className="title"><h1>Collections</h1><div className="title-tools"><Button icon="plus" onClick={() => void newCollection()}>New collection</Button></div></header>
      <div className="presets">{PRESETS.map((p) => <button key={p.name} type="button" onClick={() => go(p.path, p.params)}><b>{p.name}</b><span>{p.text}</span></button>)}</div>
      {collections.length ? <div className="folders big">{collections.map((c) => <CollectionCard key={c.id} c={c} />)}</div>
        : <Empty title="No collections yet"><p>Select images and choose Collect, or search and save the search as a collection that keeps filling itself.</p></Empty>}
    </div>
  );
}

function CollectionCard({ c }: { c: Collection }) {
  const { batch } = useDesk();
  const drop = useDrop((ids) => void batch(ids, "collect", { collection_id: c.id }, `Added to ${c.name}`));
  return (
    <button type="button" className="folder" {...(c.rule ? {} : drop)} onClick={() => go(`collection/${c.id}`)}>
      <Covers ids={c.covers} />
      <b>{c.name}</b>
      <span className="mono">{c.count}</span>
      <small>{c.rule ? `Fills itself${c.rule.q ? `: “${c.rule.q}”` : ""}` : plural(c.count, "image")}</small>
    </button>
  );
}
