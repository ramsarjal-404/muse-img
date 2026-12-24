import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { thumb, type Asset } from "./api";
import { DRAG, useDesk } from "./desk";
import { Icon, Loop } from "./ui";

const GAP = 14;
const CAPTION = 34;
interface Box { x: number; y: number; w: number; h: number }

/** Shortest-column masonry. Sizes come from the metadata, so nothing jumps while images load. */
export function arrange(items: Pick<Asset, "width" | "height">[], width: number, column: number): { boxes: Box[]; height: number } {
  const count = Math.max(1, Math.round((width + GAP) / (column + GAP)));
  const w = (width - GAP * (count - 1)) / count;
  const heights = new Array<number>(count).fill(0);
  const boxes = items.map((a) => {
    const c = heights.indexOf(Math.min(...heights));
    // Very tall scans are cropped in the overview; the preview shows them whole.
    const h = Math.min(w * 1.9, (w * a.height) / Math.max(1, a.width));
    const box = { x: c * (w + GAP), y: heights[c]!, w, h };
    heights[c]! += h + CAPTION + GAP;
    return box;
  });
  return { boxes, height: Math.max(0, ...heights) };
}

const seedOf = (id: string) => parseInt(id.slice(-2), 16) || 0;

export function Gallery({ items, total, more, column }: { items: Asset[]; total: number; more?: () => void; column: number }) {
  const { picked, pick, focus, setFocus, setStage, batch } = useDesk();
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [view, setView] = useState<[number, number]>([0, 2000]);
  const anchor = useRef<number>(0);

  useLayoutEffect(() => {
    const el = box.current!;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const { boxes, height } = useMemo(() => arrange(items, width || 1, column), [items, width, column]);

  // Only the frames near the viewport exist in the page, so large libraries stay quick.
  useEffect(() => {
    const el = box.current!, scroller = el.closest(".screen") as HTMLElement;
    let raf = 0;
    const update = () => {
      raf = 0;
      const top = scroller.getBoundingClientRect().top - el.getBoundingClientRect().top;
      setView([top - 900, top + scroller.clientHeight + 900]);
      if (more && top + scroller.clientHeight * 2 > height) more();
    };
    const queue = () => (raf ||= requestAnimationFrame(update));
    scroller.addEventListener("scroll", queue, { passive: true });
    update();
    return () => {
      scroller.removeEventListener("scroll", queue);
      cancelAnimationFrame(raf);
    };
  }, [height, more]);

  const choose = useCallback((i: number, e: { shiftKey: boolean; ctrlKey: boolean; metaKey: boolean }, toggle = false) => {
    const id = items[i]!.id;
    if (e.shiftKey) {
      const [a, b] = [Math.min(anchor.current, i), Math.max(anchor.current, i)];
      pick(new Set([...picked, ...items.slice(a, b + 1).map((x) => x.id)]));
      return;
    }
    anchor.current = i;
    if (e.ctrlKey || e.metaKey || toggle) {
      // The image being looked at counts as the first one chosen.
      const next = new Set(picked.size || !focus || focus === id || toggle || !items.some((x) => x.id === focus) ? picked : [focus]);
      if (!next.delete(id)) next.add(id);
      pick(next);
    } else {
      pick([]);
      setFocus(id);
    }
  }, [items, picked, pick, focus, setFocus]);

  const keys = (e: React.KeyboardEvent, i: number) => {
    const id = items[i]!.id;
    if (e.key === " " || e.key === "Enter") (e.preventDefault(), setStage({ items, at: i }));
    else if (e.key === "x") choose(i, { shiftKey: false, ctrlKey: true, metaKey: false });
    else if (e.key === "f") void batch([id], items[i]!.favourite ? "unfavourite" : "favourite");
    else if (e.key === "Delete") void batch(picked.size ? [...picked] : [id], "trash");
    else if (e.key.startsWith("Arrow")) {
      e.preventDefault();
      const from = boxes[i]!, [dx, dy] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key] as [number, number];
      let best = -1, score = Infinity;
      boxes.forEach((b, j) => {
        const ax = b.x - from.x, ay = b.y + (dx ? b.h / 2 - from.h / 2 : 0) - from.y;
        if (dx ? Math.sign(ax) !== dx || Math.abs(ax) < 2 : Math.sign(b.y - from.y) !== dy || Math.abs(ax) > 2) return;
        const s = Math.abs(ax) + Math.abs(ay);
        if (s < score) [best, score] = [j, s];
      });
      if (best >= 0) {
        setFocus(items[best]!.id);
        requestAnimationFrame(() => box.current?.querySelector<HTMLElement>(`[data-id="${items[best]!.id}"]`)?.focus());
      }
    }
  };

  return (
    <div ref={box} className="gallery" style={{ height }} role="list" aria-label={`${total} images`}>
      {width > 0 && items.map((a, i) => {
        const b = boxes[i]!;
        if (b.y + b.h + CAPTION < view[0] || b.y > view[1]) return null;
        const on = picked.has(a.id);
        return (
          <figure key={a.id} role="listitem" data-id={a.id} tabIndex={0} className={`frame ${on ? "picked" : ""} ${focus === a.id ? "focused" : ""}`} aria-label={`${a.title}${on ? ", selected" : ""}`}
            style={{ transform: `translate(${b.x}px, ${b.y}px)`, width: b.w }} draggable
            onDragStart={(e) => {
              const ids = on ? [...picked] : [a.id];
              e.dataTransfer.setData(DRAG, JSON.stringify(ids));
              e.dataTransfer.effectAllowed = "copyMove";
              const ghost = document.getElementById("drag-ghost")!;
              ghost.textContent = ids.length === 1 ? a.title : `${ids.length} images`;
              e.dataTransfer.setDragImage(ghost, 12, 12);
            }}
            onClick={(e) => choose(i, e)} onDoubleClick={() => setStage({ items, at: i })} onKeyDown={(e) => keys(e, i)}>
            <div className="print" style={{ height: b.h, background: a.colors[0] }}>
              <img src={thumb(a.id)} alt="" loading="lazy" decoding="async" draggable={false} />
              {on && <Loop seed={seedOf(a.id)} />}
              <button type="button" className="tick" tabIndex={-1} aria-label={on ? "Deselect" : "Select"} aria-pressed={on} onClick={(e) => (e.stopPropagation(), choose(i, e, true))}><Icon name="check" size={14} /></button>
              <button type="button" className={`love ${a.favourite ? "on" : ""}`} tabIndex={-1} aria-label={a.favourite ? "Remove from favourites" : "Add to favourites"} aria-pressed={a.favourite}
                onClick={(e) => (e.stopPropagation(), void batch([a.id], a.favourite ? "unfavourite" : "favourite"))}><Icon name="heart" size={15} /></button>
            </div>
            <figcaption><b>{a.title}</b><span>{a.artist ?? "Creator not stated"}</span></figcaption>
          </figure>
        );
      })}
    </div>
  );
}
