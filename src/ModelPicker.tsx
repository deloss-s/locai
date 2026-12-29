import { Check, ChevronDown, CircleStop, Cpu, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Model } from "./api";
import { disk, Tag } from "./ui";
import type { EngineControl } from "./useEngine";

interface Props {
  models: Model[];
  selected: string | null;
  context: number;
  control: EngineControl;
  onSelect: (id: string) => void;
  onDiscover: () => void;
}

const nameOf = (model: Model) => model.repo.split("/")[1];

export function ModelPicker({ models, selected, context, control, onSelect, onDiscover }: Props) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const model = models.find((m) => m.id === selected);
  const { engine } = control;
  const mine = engine.model_id === selected && selected !== null;
  const state = mine && engine.state === "ready" ? "Ready" : mine && engine.state === "loading" ? "Loading" : "Not loaded";

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    addEventListener("mousedown", away);
    addEventListener("keydown", escape);
    return () => {
      removeEventListener("mousedown", away);
      removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div className="picker" ref={box}>
      <button className="current" aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className={`dot ${state === "Ready" ? "on" : state === "Loading" ? "wait" : ""}`} aria-hidden />
        {model ? (
          <>
            <span className="label">{nameOf(model)}</span>
            <span className="facts">
              {disk(model.size_bytes)} · {state}
            </span>
          </>
        ) : (
          <span className="facts">Select a model</span>
        )}
        <ChevronDown size={14} aria-hidden />
      </button>
      {model &&
        (state === "Not loaded" ? (
          <button className="icon" title="Load now" aria-label="Load now" disabled={engine.busy} onClick={() => control.load(model.id, context)}>
            <Play size={14} aria-hidden />
          </button>
        ) : (
          <button className="icon" title="Unload from memory" aria-label="Unload from memory" onClick={control.unload}>
            <CircleStop size={14} aria-hidden />
          </button>
        ))}
      {open && (
        <div className="menu" role="listbox" aria-label="Models">
          {models.map((m) => (
            <button
              key={m.id}
              role="option"
              aria-selected={m.id === selected}
              disabled={m.label === "Unsupported"}
              title={m.reason ?? undefined}
              onClick={() => {
                onSelect(m.id);
                setOpen(false);
              }}
            >
              <span className="check">{m.id === selected && <Check size={14} aria-hidden />}</span>
              <span className="label">{nameOf(m)}</span>
              {engine.model_id === m.id && engine.state === "ready" && <Cpu size={13} aria-label="In memory" />}
              <span className="chip">{m.format}</span>
              <span className="chip">{m.quant}</span>
              <span className="facts">{disk(m.size_bytes)}</span>
              <Tag label={m.label} />
            </button>
          ))}
          {models.length === 0 && (
            <button onClick={onDiscover}>
              <span className="label">No text models yet. Open Discover</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}
