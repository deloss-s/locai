import { useEffect, useState } from "react";
import type { ChatSettings } from "./api";
import { NumberField, Slider } from "./fields";

type Change = (change: Partial<ChatSettings>) => void;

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
