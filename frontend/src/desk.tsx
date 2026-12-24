import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, plural, words, type Asset, type Category, type Collection } from "./api";
import { useData, useLive } from "./live";
import { useShell } from "./ui";

export type BatchAction =
  | "favourite" | "unfavourite" | "move" | "trash" | "restore" | "purge" | "approve" | "allow_sync" | "deny_sync" | "auto_sync" | "reanalyse" | "collect" | "uncollect";

/** What is on the desk: the picked images, the one being inspected, and the library's folders. */
interface Desk {
  categories: Category[];
  collections: Collection[];
  picked: Set<string>;
  pick: (ids: Iterable<string>) => void;
  focus: string | null;
  setFocus: (id: string | null) => void;
  stage: { items: Asset[]; at: number } | null;
  setStage: (s: { items: Asset[]; at: number } | null) => void;
  matches: { name: string; preview: string; items: Asset[] } | null;
  findLike: (file: File) => Promise<boolean>;
  batch: (ids: string[], action: BatchAction, extra?: { category_id?: number | null; collection_id?: number }, said?: string) => Promise<void>;
  importFiles: (files: File[]) => Promise<void>;
  newCollection: (ids?: string[]) => Promise<void>;
}
const Ctx = createContext<Desk>(null as unknown as Desk);
export const useDesk = () => useContext(Ctx);

export const DRAG = "application/x-muse-images";

export function DeskProvider({ children }: { children: ReactNode }) {
  const { revision, refresh } = useLive();
  const { say, attempt, ask } = useShell();
  const categories = useData<Category[]>("/categories", [revision]).data ?? [];
  const collections = useData<Collection[]>("/collections", [revision]).data ?? [];
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [focus, setFocus] = useState<string | null>(null);
  const [stage, setStage] = useState<Desk["stage"]>(null);
  const [matches, setMatches] = useState<Desk["matches"]>(null);

  useEffect(() => () => void (matches && URL.revokeObjectURL(matches.preview)), [matches]);

  const batch: Desk["batch"] = useCallback(async (ids, action, extra, said) => {
    if (!ids.length) return;
    if (action === "purge") {
      const ok = await ask({ title: `Delete ${plural(ids.length, "image")} for good?`, text: "The files are removed from this computer. This cannot be undone.", confirm: "Delete for good", danger: true });
      if (!ok) return;
    }
    const done = await attempt(() => api.post<{ done: number }>("/assets/batch", { ids, action, ...extra }));
    if (!done) return;
    if (action === "trash") {
      say(`${plural(ids.length, "image")} moved to the bin`, () => void batch(ids, "restore"));
      setFocus((f) => (f && ids.includes(f) ? null : f));
    } else if (said) say(said);
    if (["trash", "purge", "restore", "move"].includes(action)) setPicked(new Set());
    refresh();
  }, [ask, attempt, refresh, say]);

  const importFiles = useCallback(async (files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    say(`Adding ${plural(files.length, "file")}…`);
    const out = await attempt(() => api.post<{ new?: boolean; error?: string; name?: string }[]>("/import", form));
    if (!out) return;
    const added = out.filter((r) => r.new).length, known = out.filter((r) => r.new === false).length, failed = out.filter((r) => r.error);
    say([added && `Added ${plural(added, "image")}`, known && `${known} already in the library`, failed.length && `${plural(failed.length, "file")} not added: ${failed[0]!.error}`].filter(Boolean).join(". "));
    refresh();
  }, [attempt, refresh, say]);

  const findLike = useCallback(async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const out = await attempt(() => api.post<{ items: Asset[] }>("/search/image", form));
    if (!out) return false;
    setMatches({ name: file.name, preview: URL.createObjectURL(file), items: out.items });
    return true;
  }, [attempt]);

  const newCollection = useCallback(async (ids: string[] = []) => {
    const name = await ask({ title: "New collection", confirm: "Create", input: { label: "Name", placeholder: "Autumn campaign" }, text: ids.length ? `${plural(ids.length, "image")} will be added. The files stay in their folders.` : undefined });
    if (!name) return;
    const made = await attempt(() => api.post<{ id: number }>("/collections", { name }));
    if (made && ids.length) await batch(ids, "collect", { collection_id: made.id }, `Added to ${name}`);
    refresh();
  }, [ask, attempt, batch, refresh]);

  const value = useMemo<Desk>(() => ({
    categories, collections, picked, pick: (ids) => setPicked(new Set(ids)), focus, setFocus, stage, setStage, matches, findLike, batch, importFiles, newCollection,
  }), [categories, collections, picked, focus, stage, matches, findLike, batch, importFiles, newCollection]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function flat(tree: Category[]): { id: number; label: string; root: boolean }[] {
  return tree.flatMap((r) => (r.id === null ? [] : [{ id: r.id, label: words(r.name), root: true }, ...r.children.map((c) => ({ id: c.id!, label: `${words(r.name)} / ${words(c.name)}`, root: false }))]));
}

/** Makes an element accept images dragged from the gallery. */
export function useDrop(accept: (ids: string[]) => void) {
  const [over, setOver] = useState(false);
  return {
    "data-over": over || undefined,
    onDragOver: (e: React.DragEvent) => {
      if (!e.dataTransfer.types.includes(DRAG)) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = "move" as const;
      setOver(true);
    },
    onDragLeave: () => setOver(false),
    onDrop: (e: React.DragEvent) => {
      setOver(false);
      const data = e.dataTransfer.getData(DRAG);
      if (!data) return;
      e.preventDefault();
      e.stopPropagation();
      accept(JSON.parse(data) as string[]);
    },
  };
}
