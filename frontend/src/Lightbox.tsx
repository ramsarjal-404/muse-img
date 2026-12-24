import { useCallback, useEffect, useRef, useState } from "react";
import { original, thumb } from "./api";
import { useDesk } from "./desk";
import { Button } from "./ui";

const SHOWN = new Set(["JPEG", "PNG", "WEBP", "GIF", "AVIF", "SVG", "MPO"]);

export function Lightbox() {
  const { stage, setStage, setFocus, batch } = useDesk();
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [loved, setLoved] = useState<Record<string, boolean>>({});
  const box = useRef<HTMLDivElement>(null);
  const back = useRef<Element | null>(null);
  const open = stage !== null;
  const reset = () => (setZoom(1), setPan({ x: 0, y: 0 }));
  const step = useCallback((d: number) => {
    if (!stage) return;
    reset();
    setStage({ ...stage, at: (stage.at + d + stage.items.length) % stage.items.length });
  }, [stage, setStage]);

  useEffect(() => {
    if (!open) return;
    back.current = document.activeElement;
    box.current?.focus();
    return () => (back.current as HTMLElement | null)?.focus?.();
  }, [open]);

  if (!stage) return null;
  const a = stage.items[stage.at]!;
  const favourite = loved[a.id] ?? a.favourite;
  const love = () => (setLoved({ ...loved, [a.id]: !favourite }), void batch([a.id], favourite ? "unfavourite" : "favourite"));
  const close = () => (reset(), setStage(null));
  return (
    <div ref={box} className="lightbox" role="dialog" aria-modal="true" aria-label={a.title} tabIndex={-1}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Escape" || e.key === " ") (e.preventDefault(), close());
        else if (e.key === "ArrowRight") step(1);
        else if (e.key === "ArrowLeft") step(-1);
        else if (e.key === "f") love();
        else if (e.key === "Tab") {
          const all = [...box.current!.querySelectorAll<HTMLElement>("button")], at = all.indexOf(document.activeElement as HTMLElement);
          e.preventDefault();
          all[(at + (e.shiftKey ? -1 : 1) + all.length) % all.length]?.focus();
        }
      }}
      onWheel={(e) => setZoom((z) => Math.min(8, Math.max(1, z * (e.deltaY < 0 ? 1.15 : 1 / 1.15))))}
      onClick={(e) => e.target === e.currentTarget && close()}>
      <img key={a.id} src={SHOWN.has(a.format.toUpperCase()) ? original(a.id) : thumb(a.id)} alt={a.title} draggable={false} className={zoom > 1 ? "zoomed" : ""}
        style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`, backgroundImage: `url(${thumb(a.id)})` }}
        onDoubleClick={() => (zoom > 1 ? reset() : setZoom(2.5))}
        onPointerDown={(e) => zoom > 1 && e.currentTarget.setPointerCapture(e.pointerId)}
        onPointerMove={(e) => e.buttons && zoom > 1 && setPan((p) => ({ x: p.x + e.movementX, y: p.y + e.movementY }))} />
      <div className="lightbox-bar">
        <span className="mono">{String(stage.at + 1).padStart(2, "0")}/{String(stage.items.length).padStart(2, "0")}</span>
        <p><b>{a.title}</b> {a.artist}</p>
        <Button icon="heart" look="quiet" className={favourite ? "on" : ""} aria-label="Favourite" aria-pressed={favourite} onClick={love} />
        <Button look="quiet" onClick={() => (setFocus(a.id), close())}>Details</Button>
        <Button icon="close" look="quiet" aria-label="Close preview" onClick={close} />
      </div>
      {stage.items.length > 1 && <>
        <Button icon="left" look="quiet" className="prev" aria-label="Previous image" onClick={() => step(-1)} />
        <Button icon="right" look="quiet" className="next" aria-label="Next image" onClick={() => step(1)} />
      </>}
    </div>
  );
}
