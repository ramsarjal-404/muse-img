import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, plural, query, words, type Asset, type Category, type Understood } from "../api";
import { useDesk } from "../desk";
import { Gallery } from "../Gallery";
import { useData, useLive } from "../live";
import { go, useRoute } from "../router";
import { Button, Empty, Icon, Menu, useShell } from "../ui";

const PAGE = 120;
const SWATCHES: [string, string][] = [["Red", "#C8322B"], ["Orange", "#E07B2E"], ["Yellow", "#E8C33A"], ["Green", "#4F8A4C"], ["Teal", "#2D8C8C"], ["Blue", "#2F62B8"], ["Purple", "#7450A8"],
  ["Pink", "#E08BA5"], ["Brown", "#7A4E30"], ["Cream", "#EFE3CB"], ["Black", "#1A1A1A"], ["White", "#F7F7F5"]];
const FACETS: [string, string][] = [["style", "Style"], ["technique", "Technique"], ["mood", "Mood"], ["subject", "Subject"], ["use_case", "Good for"]];

type Facets = Record<string, { value: string; count: number }[]>;
interface Found { total: number; items: Asset[]; understood?: Understood[] }

function useImages(path: string, isSearch: boolean, revision: number) {
  const [found, setFound] = useState<Found | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const join = path.includes("?") ? "&" : "?";
  const shown = useRef(path);
  shown.current = path;
  // A new view starts at the first page; new arrivals refresh what is already loaded.
  useEffect(() => {
    let current = true;
    setFound(null);
    api.get<Found>(`${path}${join}limit=${PAGE}`).then((d) => current && (setFound(d), setError(null)), (e: Error) => current && setError(e.message));
    return () => { current = false; };
  }, [path, join]);
  useEffect(() => {
    if (!revision) return;
    let current = true;
    setFound((f) => {
      const n = Math.min(500, Math.max(PAGE, f?.items.length ?? 0));
      if (f && f.items.length <= 500) api.get<Found>(`${path}${join}limit=${isSearch ? Math.min(300, n) : n}`).then((d) => current && setFound(d), () => {});
      return f;
    });
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revision]);
  const more = useCallback(() => {
    if (isSearch || loading || !found || found.items.length >= found.total) return;
    setLoading(true);
    api.get<Found>(`${path}${join}limit=${PAGE}&offset=${found.items.length}`).then((d) => {
      setLoading(false);
      if (shown.current !== path) return; // the person has moved on to another view
      setFound((f) => {
        if (!f) return f;
        const have = new Set(f.items.map((i) => i.id));
        const items = [...f.items, ...d.items.filter((i) => !have.has(i.id))];
        // Nothing new means this is the end, whatever the total says. Otherwise it would ask forever.
        return { ...f, total: items.length > f.items.length ? d.total : items.length, items };
      });
    }, () => setTimeout(() => setLoading(false), 3000));
  }, [found, isSearch, join, loading, path]);
  return { found, error, more };
}

export function Images() {
  const route = useRoute();
  const { revision, state, refresh } = useLive();
  const { categories, collections, picked, pick, batch, matches, newCollection } = useDesk();
  const { ask, attempt } = useShell();
  const [column, setColumn] = useState(() => Number(localStorage.getItem("muse.column")) || 230);
  useEffect(() => localStorage.setItem("muse.column", String(column)), [column]);
  const p = route.params, q = p.get("q") ?? "", colors = p.getAll("colors"), tags = p.getAll("tags"), sort = p.get("sort") ?? "newest";
  const cid = route.screen === "category" ? Number(route.id) : undefined;
  const collection = route.screen === "collection" ? collections.find((c) => c.id === Number(route.id)) : undefined;

  const filters = {
    category_id: cid || undefined, unclassified: route.id === "none" || undefined, collection_id: route.screen === "collection" ? route.id : undefined,
    favourite: route.screen === "favourites", needs_review: route.screen === "review", trashed: route.screen === "trash", colors, tags,
    source: p.get("source"), license: p.get("license"), format: p.get("format"), job_id: p.get("job"),
  };
  const path = q ? `/search${query({ q, ...filters })}` : `/assets${query({ ...filters, sort: route.screen === "review" && !p.get("sort") ? "confidence" : sort })}`;
  const live = useImages(path, !!q, revision);
  const isMatches = route.screen === "matches";
  const found = isMatches ? (matches ? { total: matches.items.length, items: matches.items } : null) : live.found;
  const facets = useData<Facets>(`/facets${query({ category_id: cid || undefined })}`, [revision]).data;

  useEffect(() => pick([]), [route.screen, route.id, pick === undefined]); // eslint-disable-line react-hooks/exhaustive-deps

  const node = useMemo(() => categories.flatMap((r) => [r, ...r.children]).find((c) => c.id === cid), [categories, cid]);
  const parent = categories.find((r) => r.id === node?.parent_id);
  const title = isMatches ? "Looks like yours" : q ? `“${q}”` : node ? words(node.name) : route.id === "none" ? "Unclassified" : collection ? collection.name
    : { favourites: "Favourites", review: "To review", trash: "Bin" }[route.screen] ?? "All images";

  const filtered = !!(q || colors.length || tags.length);
  const set = (key: string, values: string[]) => {
    const next = new URLSearchParams(p);
    next.delete(key);
    values.forEach((v) => next.append(key, v));
    location.hash = `#/${route.screen}${route.id ? "/" + route.id : ""}${next.size ? "?" + next.toString() : ""}`;
  };
  const flip = (key: string, list: string[], v: string) => set(key, list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const saveSearch = async () => {
    const name = await ask({ title: "Save as smart collection", text: "It fills itself with everything that matches, now and later.", confirm: "Save", input: { label: "Name", value: q || tags.map((t) => t.split(":")[1]).join(", ") } });
    const clean = Object.fromEntries(Object.entries(filters).filter(([k, v]) => v && k !== "collection_id" && !(Array.isArray(v) && !v.length)));
    if (name && (await attempt(() => api.post("/collections", { name, rule: { q, filters: clean } }), `Saved “${name}”`))) refresh();
  };
  /** The screen loads images as you scroll, so the whole bin has to be listed first. */
  const emptyBin = async () => {
    const ids: string[] = [];
    for (let total = 1; ids.length < Math.min(total, 5000);) {
      const page = await attempt(() => api.get<{ total: number; items: { id: string }[] }>(`/assets${query({ trashed: true, limit: 500, offset: ids.length })}`));
      if (!page) return;
      if (!page.items.length) break;
      total = page.total;
      ids.push(...page.items.map((i) => i.id));
    }
    await batch(ids, "purge");
  };
  return (
    <div className="screen">
      <header className="title">
        <div>
          {parent && <button type="button" className="crumb" onClick={() => go(`category/${parent.id}`)}>{words(parent.name)}</button>}
          <h1>{title}</h1>
        </div>
        <span className="mono count">{found ? found.total.toLocaleString() : "…"}{!filtered && !!node?.virtual && ` (${node.count} filed here, ${node.virtual} also fit)`}</span>
        <div className="title-tools">
          {node && <CategoryMenu node={node} />}
          {collection && <CollectionMenu id={collection.id} name={collection.name} />}
          {filtered && !isMatches && <Button icon="stack" onClick={() => void saveSearch()}>Save as collection</Button>}
          {route.screen === "review" && !!found?.total && <Button icon="check" onClick={() => void batch(found.items.map((i) => i.id), "approve", {}, "Approved")}>Approve all shown</Button>}
          {route.screen === "trash" && !filtered && !!found?.total && <Button look="danger" onClick={() => void emptyBin()}>Empty bin</Button>}
        </div>
      </header>

      {isMatches && matches && <div className="reference"><img src={matches.preview} alt="Your reference" /><p>Closest to <b>{matches.name}</b>. The picture stayed on this computer.</p></div>}
      {found && "understood" in found && !!found.understood?.length && (
        <p className="understood">Read as {found.understood.map((u, i) => <span key={i}>{u.hex && <i style={{ background: u.hex }} />}{u.value}</span>)}</p>
      )}
      {node && node.children.length > 0 && (
        <nav className="subnav" aria-label="Subcategories">
          {node.children.filter((c) => c.count).map((c) => <button key={c.id} type="button" onClick={() => go(`category/${c.id}`)}>{words(c.name)} <small>{c.count}</small></button>)}
        </nav>
      )}

      {!isMatches && (
        <div className="filters">
          <div className="swatches" role="group" aria-label="Filter by colour">
            {SWATCHES.map(([name, hex]) => <button key={hex} type="button" title={name} aria-label={name} aria-pressed={colors.includes(hex)} style={{ background: hex }} onClick={() => flip("colors", colors, hex)} />)}
            {colors.filter((c) => !SWATCHES.some((s) => s[1] === c)).map((c) => <button key={c} type="button" aria-label={c} aria-pressed style={{ background: c }} onClick={() => flip("colors", colors, c)} />)}
          </div>
          {FACETS.map(([kind, label]) => facets?.[kind]?.length ? (
            <Menu key={kind} label={label} icon="down" text={label} items={facets[kind].slice(0, 24).map((f) => ({ label: `${tags.includes(`${kind}:${f.value}`) ? "✓ " : ""}${f.value}  ${f.count}`, run: () => flip("tags", tags, `${kind}:${f.value}`) }))} />
          ) : null)}
          {tags.map((t) => <button key={t} type="button" className="chip on" onClick={() => flip("tags", tags, t)}>{t.split(":")[1]} <Icon name="close" size={12} /></button>)}
          <div className="view-tools">
          {!q && (
            <select aria-label="Sort" value={sort} onChange={(e) => set("sort", [e.target.value])}>
              <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="largest">Largest first</option><option value="quality">Best quality</option>
              <option value="title">Title</option><option value="confidence">Least certain</option>
            </select>
          )}
          <input type="range" min={120} max={460} value={column} aria-label="Thumbnail size" onChange={(e) => setColumn(Number(e.target.value))} />
          </div>
        </div>
      )}

      {live.error && !isMatches ? <Empty title="This view did not load">{live.error}</Empty> : found && found.items.length === 0 ? (
        <Nothing screen={route.screen} filtered={filtered} empty={!state?.counts.images} />
      ) : found ? <Gallery items={found.items} total={found.total} more={isMatches ? undefined : live.more} column={column} /> : null}
      {picked.size > 0 && found && <SelectionBar items={found.items} newCollection={newCollection} trash={route.screen === "trash"} />}
    </div>
  );
}

function Nothing({ screen, filtered, empty }: { screen: string; filtered: boolean; empty: boolean }) {
  if (filtered) return <Empty title="Nothing matches"><p>Try fewer words or clear a filter.</p><Button onClick={() => go("images")}>Show all images</Button></Empty>;
  if (screen === "review") return <Empty title="Nothing to review"><p>Images Muse is unsure about wait here for you.</p></Empty>;
  if (screen === "trash") return <Empty title="The bin is empty" />;
  if (empty) return <Empty title="Your library is empty"><p>Tell Muse what to look for, or drop image files anywhere in this window.</p><Button look="solid" onClick={() => go("research")}>Start research</Button></Empty>;
  return <Empty title="Nothing here yet"><p>Drag images here from another view, or start research on this subject.</p></Empty>;
}

function SelectionBar({ items, newCollection, trash }: { items: Asset[]; newCollection: (ids: string[]) => Promise<void>; trash: boolean }) {
  const { picked, pick, batch, categories, collections } = useDesk();
  const ids = [...picked];
  return (
    <div className="selection" role="toolbar" aria-label="Selected images">
      <b>{plural(ids.length, "image")}</b>
      <Button look="quiet" onClick={() => pick(items.map((i) => i.id))}>Select all shown</Button>
      <span className="rule" />
      {trash ? <>
        <Button icon="reload" onClick={() => void batch(ids, "restore", {}, "Restored")}>Restore</Button>
        <Button icon="trash" look="danger" onClick={() => void batch(ids, "purge")}>Delete for good</Button>
      </> : <>
        <Button icon="heart" look="quiet" aria-label="Add to favourites" onClick={() => void batch(ids, "favourite", {}, "Added to favourites")} />
        <Menu label="Move to folder" icon="folder" text="Move" items={categories.flatMap((r) => [{ label: words(r.name), off: r.id === null, run: () => void batch(ids, "move", { category_id: r.id }, `Moved to ${words(r.name)}`) },
          ...r.children.map((c) => ({ label: `   ${words(c.name)}`, run: () => void batch(ids, "move", { category_id: c.id }, `Moved to ${words(c.name)}`) }))])} />
        <Menu label="Add to collection" icon="stack" text="Collect" items={[...collections.filter((c) => !c.rule).map((c) => ({ label: c.name, run: () => void batch(ids, "collect", { collection_id: c.id }, `Added to ${c.name}`) })), null,
          { label: "New collection…", run: () => void newCollection(ids) }]} />
        <Menu label="More actions" items={[{ label: "Mark as reviewed", run: () => void batch(ids, "approve", {}, "Marked as reviewed") }, { label: "Analyse again", run: () => void batch(ids, "reanalyse", {}, "Analysed again") }, null,
          { label: "I may share these files on GitHub", run: () => void batch(ids, "allow_sync", {}, "Files may be shared") }, { label: "Never share these files", run: () => void batch(ids, "deny_sync", {}, "Files stay on this computer") }, { label: "Decide sharing by licence", run: () => void batch(ids, "auto_sync", {}, "Decided by licence") }]} />
        <Button icon="trash" look="quiet" aria-label="Move to bin" onClick={() => void batch(ids, "trash")} />
      </>}
      <Button icon="close" look="quiet" aria-label="Clear selection" onClick={() => pick([])} />
    </div>
  );
}

function CategoryMenu({ node }: { node: Category }) {
  const { categories } = useDesk();
  const { ask, attempt } = useShell();
  const { refresh } = useLive();
  const run = async (work: () => Promise<unknown>, said: string) => { if (await attempt(work, said)) refresh(); };
  const roots = categories.filter((r) => r.id !== null && r.id !== node.id);
  const siblings = node.parent_id ? categories.find((r) => r.id === node.parent_id)!.children.filter((c) => c.id !== node.id) : roots;
  return (
    <Menu label="Folder actions" text="Organise" icon="down" items={[
      { label: "Rename…", run: () => void ask({ title: "Rename folder", confirm: "Rename", input: { label: "Name", value: words(node.name) } }).then<unknown>((name) => name && run(() => api.patch(`/categories/${node.id}`, { name }), "Renamed")) },
      ...(node.parent_id === null ? [{ label: "New subfolder…", run: () => void ask({ title: `New folder in ${words(node.name)}`, confirm: "Create", input: { label: "Name" } }).then<unknown>((name) => name && run(() => api.post("/categories", { name, parent_id: node.id }), "Folder created")) }] : []),
      null,
      ...siblings.slice(0, 14).map((s) => ({ label: `Merge into ${words(s.name)}`, run: () => void ask({ title: `Merge ${words(node.name)} into ${words(s.name)}?`, text: `${plural(node.parent_id ? node.count : node.total, "image")} will move and the folder ${words(node.name)} goes away.`, confirm: "Merge" }).then<unknown>((ok) => ok && run(() => api.post(`/categories/${node.id}/merge?into=${s.id}`), "Merged").then(() => go(`category/${s.id}`))) })),
      ...(node.parent_id ? [null, ...roots.filter((r) => r.id !== node.parent_id).slice(0, 12).map((r) => ({ label: `Move under ${words(r.name)}`, run: () => void run(() => api.patch(`/categories/${node.id}`, { parent_id: r.id }), "Moved") }))] : []),
      null,
      { label: "Remove folder…", danger: true, run: () => void ask({ title: `Remove ${words(node.name)}?`, text: "Its images move up one level. None are deleted.", confirm: "Remove folder" }).then<unknown>((ok) => ok && run(() => api.del(`/categories/${node.id}`), "Folder removed").then(() => go("images"))) },
    ]} />
  );
}

function CollectionMenu({ id, name }: { id: number; name: string }) {
  const { ask, attempt } = useShell();
  const { refresh } = useLive();
  return (
    <Menu label="Collection actions" items={[
      { label: "Rename…", run: () => void ask({ title: "Rename collection", confirm: "Rename", input: { label: "Name", value: name } }).then(async (n) => { if (n && (await attempt(() => api.patch(`/collections/${id}`, { name: n }), "Renamed"))) refresh(); }) },
      { label: "Delete collection…", danger: true, run: () => void ask({ title: `Delete “${name}”?`, text: "The images stay in the library.", confirm: "Delete collection", danger: true }).then(async (ok) => { if (ok && (await attempt(() => api.del(`/collections/${id}`), "Collection deleted"))) (refresh(), go("collections")); }) },
    ]} />
  );
}
