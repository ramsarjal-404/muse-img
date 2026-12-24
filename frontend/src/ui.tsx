import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";

const PATHS: Record<string, string> = {
  compass: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM15.5 8.5l-2 5-5 2 2-5 5-2Z",
  images: "M4 5h12v11H4zM8 19h12V8M4 13l3.5-3.5 4 4 2-2 2.5 2.5",
  folder: "M3.5 6.5h6l2 2.5h9v9.5h-17z",
  stack: "M12 4 3.5 8.5 12 13l8.5-4.5L12 4ZM4 12.5l8 4.2 8-4.2M4 16.3l8 4.2 8-4.2",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12ZM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
  tray: "M12 4v9m0 0 3.5-3.5M12 13 8.5 9.5M4 14.5v5h16v-5",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 7v5.3l3.3 2",
  branch: "M7 7.5v9M7 7.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM7 20.500a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM17 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM17 10c0 4-10 2.5-10 6.5",
  copies: "M8.5 8.500h11v11h-11zM15.5 8.500v-4h-11v11h4",
  gear: "M12 15.200a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.400ZM12 3v2.500M12 18.500V21M3 12h2.500M18.5 12H21M5.600 5.600l1.800 1.800M16.600 16.600l1.800 1.800M18.4 5.600l-1.800 1.800M7.4 16.600l-1.800 1.800",
  check: "m5 12.5 4.5 4.500L19 7.5",
  flag: "M6 21V4.500h11.500l-2.5 4 2.5 4H6",
  trash: "M4.5 7h15M9.5 7V4.500h5V7M6.5 7l1 13h9l1-13M10 10.500v6M14 10.500v6",
  search: "M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13ZM15.300 15.300 20 20",
  close: "m6 6 12 12M18 6 6 18",
  plus: "M12 5v14M5 12h14",
  heart: "M12 19.500S4 14.800 4 9.300A4.300 4.300 0 0 1 12 7.200a4.300 4.300 0 0 1 8 2.100c0 5.5-8 10.2-8 10.200Z",
  play: "M8 5.500v13l10.5-6.500z",
  pause: "M8.5 5.500v13M15.5 5.500v13",
  stop: "M6.5 6.500h11v11h-11z",
  link: "M10 14a4 4 0 0 0 5.700 0l3-3A4 4 0 0 0 13 5.300l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3A4 4 0 0 0 11 18.700l1-1",
  dots: "M6 12h.01M12 12h.01M18 12h.01",
  left: "m14.5 5.5-6.5 6.5 6.5 6.5",
  right: "m9.5 5.5 6.5 6.5-6.5 6.5",
  down: "m6 9.5 6 6 6-6",
  reload: "M19.5 12a7.5 7.5 0 1 1-2.2-5.300L19.5 9M19.5 4.500V9H15",
  camera: "M4 8h3.500L9 5.500h6L16.5 8H20v11H4zM12 16.300a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM3.5 12h17M12 3c5 5.5 5 12.5 0 18-5-5.5-5-12.5 0-18Z",
  expand: "M14 4.500h5.500V10M10 19.500H4.500V14M19.5 4.5 13.5 10.500M4.5 19.500l6-6",
};
export function Icon({ name, size = 18 }: { name: string; size?: number }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} strokeWidth={name === "dots" ? 3 : undefined} />
    </svg>
  );
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { icon?: string; look?: "solid" | "plain" | "quiet" | "danger"; busy?: boolean };
export function Button({ icon, look = "plain", busy, children, className = "", ...rest }: ButtonProps) {
  return (
    <button type="button" className={`btn btn-${look} ${children ? "" : "btn-icon"} ${className}`} disabled={busy || rest.disabled} {...rest}>
      {icon && <Icon name={icon} size={17} />}
      {children && <span>{children}</span>}
    </button>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="field-control">{children(id)}</div>
      {hint && <p className="hint">{hint}</p>}
    </div>
  );
}

export function Toggle({ on, onChange, label, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} className="toggle" onClick={() => onChange(!on)}>
      <i />
    </button>
  );
}

/** Saves when the user leaves the field or presses Enter, not on every keystroke. */
export function LazyInput({ value, onSave, ...rest }: Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & { value: string | number; onSave: (v: string) => void }) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const save = () => text !== String(value) && onSave(text);
  return <input {...rest} value={text} onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} />;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Loop seed={title.length} />
      <h2>{title}</h2>
      {children && <div>{children}</div>}
    </div>
  );
}

export function Bar({ value, tone = "" }: { value: number; tone?: string }) {
  return (
    <div className={`bar ${tone}`} role="progressbar" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
      <i style={{ transform: `scaleX(${Math.min(1, value)})` }} />
    </div>
  );
}

const LOOPS = [
  "M58 5C30 2 5 16 4 49c-1 31 19 46 47 46 30 0 46-19 45-47C95 19 74 4 41 8",
  "M46 6C16 6 3 27 5 54c2 27 22 42 50 40 27-2 42-22 40-48C93 18 71 3 38 9",
  "M63 7C38 0 9 12 5 43 1 74 22 96 52 95c29-1 45-20 44-46C95 22 78 5 50 6",
];
/** The grease-pencil ring a picture editor draws round a frame on a contact sheet. */
export function Loop({ seed = 0 }: { seed?: number }) {
  return (
    <svg className="loop" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <path d={LOOPS[Math.abs(seed) % LOOPS.length]} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

// -- dialogs -----------------------------------------------------------------------------------
export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    d?.showModal();
    return () => d?.close();
  }, []);
  return (
    <dialog ref={ref} className={wide ? "wide" : ""} aria-label={title} onCancel={(e) => (e.preventDefault(), onClose())} onClick={(e) => e.target === ref.current && onClose()}>
      <div className="dialog-body">
        <header>
          <h2>{title}</h2>
          <Button icon="close" look="quiet" aria-label="Close" onClick={onClose} />
        </header>
        {children}
      </div>
    </dialog>
  );
}

interface Ask { title: string; text?: ReactNode; confirm: string; danger?: boolean; input?: { label: string; value?: string; placeholder?: string } }
interface Notice { id: number; text: string; bad?: boolean; undo?: () => void }
interface Shell {
  ask: (a: Ask) => Promise<string | null>;
  say: (text: string, undo?: () => void) => void;
  /** Run something and show its error, if any, as a notice. */
  attempt: <T,>(work: () => Promise<T>, done?: string) => Promise<T | undefined>;
}
const ShellCtx = createContext<Shell>(null as unknown as Shell);
export const useShell = () => useContext(ShellCtx);

export function ShellProvider({ children }: { children: ReactNode }) {
  const [question, setQuestion] = useState<(Ask & { answer: (v: string | null) => void }) | null>(null);
  const [notices, setNotices] = useState<Notice[]>([]);
  const next = useRef(1);
  const show = useCallback((n: Omit<Notice, "id">) => {
    const id = next.current++;
    setNotices((l) => [...l.slice(-3), { ...n, id }]);
    setTimeout(() => setNotices((l) => l.filter((x) => x.id !== id)), n.bad || n.undo ? 9000 : 4500);
  }, []);
  const ask = useCallback((a: Ask) => new Promise<string | null>((resolve) => setQuestion({ ...a, answer: (v) => (setQuestion(null), resolve(v)) })), []);
  const say = useCallback((text: string, undo?: () => void) => show({ text, undo }), [show]);
  const attempt = useCallback(async <T,>(work: () => Promise<T>, done?: string) => {
    try {
      const out = await work();
      if (done) show({ text: done });
      return out;
    } catch (e) {
      show({ text: (e as Error).message, bad: true });
      return undefined;
    }
  }, [show]);
  return (
    <ShellCtx.Provider value={{ ask, say, attempt }}>
      {children}
      {question && <Question {...question} />}
      <div className="notices" role="status" aria-live="polite">
        {notices.map((n) => (
          <div key={n.id} className={`notice ${n.bad ? "bad" : ""}`}>
            <span>{n.text}</span>
            {n.undo && <button type="button" onClick={() => (n.undo?.(), setNotices((l) => l.filter((x) => x.id !== n.id)))}>Undo</button>}
            <button type="button" aria-label="Dismiss" onClick={() => setNotices((l) => l.filter((x) => x.id !== n.id))}><Icon name="close" size={14} /></button>
          </div>
        ))}
      </div>
    </ShellCtx.Provider>
  );
}

function Question({ title, text, confirm, danger, input, answer }: Ask & { answer: (v: string | null) => void }) {
  const [value, setValue] = useState(input?.value ?? "");
  return (
    <Dialog title={title} onClose={() => answer(null)}>
      <form onSubmit={(e) => (e.preventDefault(), answer(input ? value.trim() || null : "yes"))}>
        {text && <div className="dialog-text">{text}</div>}
        {input && <Field label={input.label}>{(id) => <input id={id} autoFocus value={value} placeholder={input.placeholder} onChange={(e) => setValue(e.target.value)} />}</Field>}
        <footer>
          <Button onClick={() => answer(null)}>Cancel</Button>
          <Button type="submit" look={danger ? "danger" : "solid"} autoFocus={!input}>{confirm}</Button>
        </footer>
      </form>
    </Dialog>
  );
}

// -- menus -------------------------------------------------------------------------------------
export interface MenuItem { label: string; run: () => void; danger?: boolean; off?: boolean }
export function Menu({ label, icon = "dots", text, items }: { label: string; icon?: string; text?: string; items: (MenuItem | null)[] }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => !box.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") (e.stopPropagation(), setOpen(false), box.current?.querySelector("button")?.focus());
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const all = [...(box.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]:not(:disabled)") ?? [])];
        const at = all.indexOf(document.activeElement as HTMLButtonElement);
        all[(at + (e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length]?.focus();
      }
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", key, true);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", key, true);
    };
  }, [open]);
  return (
    <div className="menu" ref={box}>
      <Button icon={icon} look="quiet" aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={(e) => (e.stopPropagation(), setOpen(!open))}>{text}</Button>
      {open && (
        <div role="menu" className="menu-list">
          {items.map((m, i) => (m ? (
            <button key={m.label} type="button" role="menuitem" disabled={m.off} className={m.danger ? "danger" : ""} onClick={(e) => (e.stopPropagation(), setOpen(false), m.run())}>{m.label}</button>
          ) : <hr key={i} />))}
        </div>
      )}
    </div>
  );
}
