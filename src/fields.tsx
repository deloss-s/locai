import { useEffect, useState } from "react";

/** Text of a number field. The value is saved when you leave the field or press Return. */
export function NumberField({ label, value, min, max, step, empty, onChange }: {
  label: string;
  value: number | null;
  min: number;
  max?: number;
  step: number;
  empty?: string;
  onChange: (value: number | null) => void;
}) {
  const [text, setText] = useState("");
  const shown = value === null ? "" : String(value);
  useEffect(() => setText(shown), [shown]);
  const save = () => {
    if (empty && !text.trim()) return onChange(null);
    const number = Number(text);
    if (!text.trim() || !Number.isFinite(number)) return setText(shown);
    const fixed = Math.min(max ?? Infinity, Math.max(min, step >= 1 ? Math.round(number) : number));
    setText(String(fixed));
    if (fixed !== value) onChange(fixed);
  };
  return (
    <input
      className="number"
      inputMode="decimal"
      aria-label={label}
      value={text}
      placeholder={empty}
      onChange={(e) => setText(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
    />
  );
}

export function Slider({ label, value, min, max, onChange }: { label: string; value: number; min: number; max: number; onChange: (value: number) => void }) {
  const [moving, setMoving] = useState<number | null>(null);
  const save = () => {
    if (moving !== null && moving !== value) onChange(moving);
    setMoving(null);
  };
  return (
    <div className="setting">
      <div className="line">
        <span>{label}</span>
        <NumberField label={label} value={moving ?? value} min={min} max={max} step={0.05} onChange={(v) => onChange(v!)} />
      </div>
      <input
        type="range"
        aria-label={`${label} slider`}
        min={min}
        max={max}
        step={0.05}
        value={moving ?? value}
        style={{ "--share": `${(((moving ?? value) - min) / (max - min)) * 100}%` } as React.CSSProperties}
        onChange={(e) => setMoving(+e.target.value)}
        onPointerUp={save}
        onKeyUp={save}
        onBlur={save}
      />
    </div>
  );
}
