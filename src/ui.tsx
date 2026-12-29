import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { messageOf, type Label } from "./api";

const GIB = 1024 ** 3;
/** Memory is counted in 1024s and disk in 1000s, the same way macOS shows them. */
export const memory = (bytes: number) => `${+(bytes / GIB).toFixed(1)} GB`;
export const disk = (bytes: number) => {
  if (bytes >= 1e12) return `${(bytes / 1e12).toFixed(2)} TB`;
  if (bytes >= 1e11) return `${(bytes / 1e9).toFixed(0)} GB`;
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.ceil(bytes / 1e6)} MB`;
};

/** Loads a value, keeps the old one on screen while reloading. */
export function useLoad<T>(load: () => Promise<T>) {
  const [value, setValue] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0);
  const reload = useCallback(async () => {
    const turn = ++latest.current;
    setBusy(true);
    try {
      const next = await load();
      if (turn !== latest.current) return;
      setValue(next);
      setError(null);
    } catch (e) {
      if (turn === latest.current) setError(messageOf(e));
    } finally {
      if (turn === latest.current) setBusy(false);
    }
  }, [load]);
  useEffect(() => void reload(), [reload]);
  return { value, setValue, error, setError, busy, reload };
}

export const Page = ({ children }: { children: ReactNode }) => <div className="page">{children}</div>;

interface TabsProps<T extends string> {
  label: string;
  names: readonly T[];
  current: T;
  onChange: (name: T) => void;
}
export const Tabs = <T extends string>({ label, names, current, onChange }: TabsProps<T>) => (
  <div className="segments" role="group" aria-label={label}>
    {names.map((name) => (
      <button key={name} aria-pressed={current === name} onClick={() => onChange(name)}>{name}</button>
    ))}
  </div>
);

export function ErrorBox({ children, action, onAction }: { children: ReactNode; action?: string; onAction?: () => void }) {
  return (
    <div className="error" role="alert">
      <p>{children}</p>
      {action && (
        <button className="button" onClick={onAction}>
          {action}
        </button>
      )}
    </div>
  );
}

const TONES: Record<Label, string> = {
  Recommended: "good",
  Fits: "good",
  Tight: "warn",
  "Won’t fit": "bad",
  Unsupported: "off",
};
export const Tag = ({ label }: { label: Label }) => <span className={`tag ${TONES[label]}`}>{label}</span>;

interface DialogProps {
  title: string;
  children: ReactNode;
  confirm: string;
  danger?: boolean;
  onConfirm: () => Promise<void>;
  onClose: () => void;
}
export function Confirm({ title, children, confirm, danger, onConfirm, onClose }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => ref.current?.showModal(), []);
  const accept = async () => {
    setBusy(true);
    try {
      await onConfirm();
      onClose();
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
    }
  };
  return (
    <dialog ref={ref} onClose={onClose} aria-label={title}>
      <h2>{title}</h2>
      <div className="body">{children}</div>
      {error && <p className="problem">{error}</p>}
      <footer>
        <button className="button" autoFocus onClick={onClose}>
          Cancel
        </button>
        <button className={`button ${danger ? "danger" : "primary"}`} onClick={accept} disabled={busy}>
          {confirm}
        </button>
      </footer>
    </dialog>
  );
}
