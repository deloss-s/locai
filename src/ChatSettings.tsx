import { useEffect, useState } from "react";
import type { ChatSettings } from "./api";

type Change = (change: Partial<ChatSettings>) => void;

/** Text of a number field. The value is saved when you leave the field or press Return. */
function NumberField({ label, value, min, max, step, empty, onChange }: {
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

function Slider({ label, value, min, max, onChange }: { label: string; value: number; min: number; max: number; onChange: (value: number) => void }) {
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

export function ChatSettingsPanel({ settings, limit, onChange }: { settings: ChatSettings; limit: number | null; onChange: Change }) {
  const [prompt, setPrompt] = useState(settings.system_prompt);
  useEffect(() => setPrompt(settings.system_prompt), [settings.system_prompt]);
  return (
    <aside className="panel" aria-label="Chat settings">
      <div className="setting">
        <label htmlFor="system">System prompt</label>
        <textarea
          id="system"
          rows={6}
          value={prompt}
          placeholder="How the model should behave"
          onChange={(e) => setPrompt(e.target.value)}
          onBlur={() => prompt !== settings.system_prompt && onChange({ system_prompt: prompt })}
        />
      </div>
      <Slider label="Temperature" value={settings.temperature} min={0} max={2} onChange={(temperature) => onChange({ temperature })} />
      <Slider label="Top P" value={settings.top_p} min={0.05} max={1} onChange={(top_p) => onChange({ top_p })} />
      <div className="setting">
        <div className="line">
          <span>Max tokens</span>
          <NumberField label="Max tokens" value={settings.max_tokens} min={1} step={1} empty="No limit" onChange={(max_tokens) => onChange({ max_tokens })} />
        </div>
      </div>
      <div className="setting">
        <div className="line">
          <span>Context length</span>
          <NumberField label="Context length" value={settings.context_length} min={512} max={limit ?? undefined} step={1} onChange={(v) => onChange({ context_length: v! })} />
        </div>
        <p className="note">
          How much of the chat the model remembers, in tokens. More takes more memory.
          {limit && <> This model allows up to {limit.toLocaleString("en-US")}.</>}
        </p>
      </div>
    </aside>
  );
}
