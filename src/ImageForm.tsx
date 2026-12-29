import { open } from "@tauri-apps/plugin-dialog";
import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, messageOf, type ImageSettings, type Kind, type Model } from "./api";
import { NumberField, Slider } from "./fields";
import { disk } from "./ui";

/** Empty steps and guidance mean the model's own values. An empty seed is a new one every time. */
export type Form = ImageSettings & { count: number };

const EMPTY: Form = {
  model_id: null, prompt: "", negative_prompt: "", width: 1024, height: 1024, steps: null, guidance: null, seed: null, loras: [], count: 1,
};
const SIZES = [
  ["Square", [[1024, 1024], [768, 768], [512, 512]]],
  ["Landscape", [[1152, 896], [1216, 832], [1344, 768], [1536, 1024]]],
  ["Portrait", [[896, 1152], [832, 1216], [768, 1344], [1024, 1536]]],
] as const;
const MAX_SEED = 2 ** 32 - 1;
const nameOf = (m: Model) => m.repo.split("/")[1];

/** The form is kept between launches. */
export function useForm(models: Model[] | null) {
  const [form, setForm] = useState<Form>(() => {
    try {
      return { ...EMPTY, ...JSON.parse(localStorage.getItem("images") ?? "{}") };
    } catch {
      return EMPTY;
    }
  });
  useEffect(() => localStorage.setItem("images", JSON.stringify(form)), [form]);
  const usable = (models ?? []).filter((m) => m.kind === "image" && m.label !== "Unsupported");
  const model = usable.find((m) => m.id === form.model_id) ?? usable.find((m) => m.label !== "Won’t fit");
  // LoRAs that were deleted or belong to another model stay out of sight and out of the request.
  const suits = (m: Model) => m.kind === "lora" && !m.reason && (!m.options || m.options.family === model?.options?.family);
  const fitting = model?.options?.lora ? (models ?? []).filter(suits) : [];
  const loras = form.loras.filter((l) => fitting.some((m) => m.id === l.id));
  return { form, setForm, usable, model, fitting, loras };
}

export type FormControl = ReturnType<typeof useForm>;

function Loras({ control, reloadModels, onSearch }: { control: FormControl; reloadModels: () => Promise<void>; onSearch: (kind: Kind) => void }) {
  const { form, setForm, fitting, loras } = control;
  const [problem, setProblem] = useState<string | null>(null);
  const add = (id: string, name: string) => setForm((f) => ({ ...f, loras: [...loras, { id, name, strength: 1 }] }));
  const choose = async (value: string) => {
    setProblem(null);
    if (value === "search") return onSearch("lora");
    if (value !== "file") {
      const lora = fitting.find((m) => m.id === value)!;
      return add(value, nameOf(lora));
    }
    const path = await open({ title: "Choose a LoRA", filters: [{ name: "LoRA", extensions: ["safetensors"] }] });
    if (!path) return;
    try {
      const { id } = await api.addLora(path);
      await reloadModels();
      add(id, id.split("#")[0].split("/")[1]);
    } catch (e) {
      setProblem(messageOf(e));
    }
  };
  const made = loras.map((l) => fitting.find((m) => m.id === l.id)?.settings).find(Boolean);
  const applied = made && form.steps === made.steps && form.guidance === made.guidance;
  return (
    <div className="setting">
      <div className="line">
        <span>LoRA</span>
        <select className="add" value="" aria-label="Add a LoRA" disabled={loras.length >= 5} onChange={(e) => void choose(e.target.value)}>
          <option value="" disabled>Add…</option>
          {fitting.filter((m) => !loras.some((l) => l.id === m.id)).map((m) => (
            <option key={m.id} value={m.id}>{nameOf(m)} · {m.quant} · {disk(m.size_bytes)}</option>
          ))}
          <option value="file">From a file…</option>
          <option value="search">Find more…</option>
        </select>
      </div>
      {problem && <p className="problem">{problem}</p>}
      {loras.map((l) => (
        <div className="lora" key={l.id}>
          <div className="line">
            <p className="name">{l.name}</p>
            <button className="icon small" title="Remove" aria-label={`Remove ${l.name}`} onClick={() => setForm({ ...form, loras: loras.filter((x) => x.id !== l.id) })}>
              <X size={14} aria-hidden />
            </button>
          </div>
          <Slider label="Strength" value={l.strength} min={0} max={2} onChange={(strength) => setForm({ ...form, loras: loras.map((x) => (x.id === l.id ? { ...x, strength } : x)) })} />
        </div>
      ))}
      {made && !applied && (
        <p className="note">
          Made for {made.steps} steps and guidance {made.guidance}.{" "}
          <button className="link" onClick={() => setForm({ ...form, steps: made.steps, guidance: made.guidance })}>Use them</button>
        </p>
      )}
    </div>
  );
}

interface Props {
  control: FormControl;
  reloadModels: () => Promise<void>;
  onSearch: (kind: Kind) => void;
  onGenerate: () => void;
}

export function ImageForm({ control, reloadModels, onSearch, onGenerate }: Props) {
  const { form, setForm, usable, model } = control;
  const change = (values: Partial<Form>) => setForm((f) => ({ ...f, ...values }));
  const options = model?.options;
  const guidance = form.guidance ?? options?.default_guidance ?? null;
  const row = (label: string, field: React.ReactNode) => (
    <div className="line field">
      <span>{label}</span>
      {field}
    </div>
  );
  return (
    <aside className="panel left" aria-label="Image settings">
      <div
        className="fields"
        onKeyDown={(e) => {
          if (e.key !== "Enter" || !e.metaKey || !(e.target instanceof HTMLTextAreaElement)) return;
          e.preventDefault();
          onGenerate();
        }}
      >
        <div className="setting">
          <label htmlFor="image-model">Model</label>
          {usable.length > 0 ? (
            <select id="image-model" value={model?.id ?? ""} onChange={(e) => change({ model_id: e.target.value, steps: null, guidance: null })}>
              {!model && <option value="" disabled>Select a model</option>}
              {usable.map((m) => (
                <option key={m.id} value={m.id}>{nameOf(m)} · {disk(m.size_bytes)}{m.label === "Tight" || m.label === "Won’t fit" ? ` · ${m.label}` : ""}</option>
              ))}
            </select>
          ) : (
            <button className="button wide" onClick={() => onSearch("image")}>Find an image model</button>
          )}
        </div>
        <div className="setting">
          <label htmlFor="prompt">Prompt</label>
          <textarea id="prompt" rows={6} value={form.prompt} placeholder="Describe the picture" onChange={(e) => change({ prompt: e.target.value })} />
          {options?.negative && guidance !== 1 && (
            <>
              <label htmlFor="negative">Negative prompt</label>
              <textarea id="negative" rows={2} value={form.negative_prompt} placeholder="What to avoid" onChange={(e) => change({ negative_prompt: e.target.value })} />
            </>
          )}
        </div>
        <div className="setting">
          {row(
            "Size",
            <select aria-label="Size" value={`${form.width}x${form.height}`} onChange={(e) => {
              const [width, height] = e.target.value.split("x").map(Number);
              change({ width, height });
            }}>
              {SIZES.map(([name, sizes]) => (
                <optgroup key={name} label={name}>
                  {sizes.map(([w, h]) => <option key={`${w}x${h}`} value={`${w}x${h}`}>{w} × {h}</option>)}
                </optgroup>
              ))}
            </select>,
          )}
          {options?.steps != null && row("Steps", <NumberField label="Steps" value={form.steps ?? options.steps} min={1} max={150} step={1} empty={`${options.steps}`} onChange={(steps) => change({ steps })} />)}
          {options?.guidance && row("Guidance", <NumberField label="Guidance" value={guidance} min={1} max={20} step={0.1} empty={options.default_guidance === null ? "Auto" : `${options.default_guidance}`} onChange={(guidance) => change({ guidance })} />)}
          {row("Seed", <NumberField label="Seed" value={form.seed} min={0} max={MAX_SEED} step={1} empty="Random" onChange={(seed) => change({ seed })} />)}
          {row("Number of images", <NumberField label="Number of images" value={form.count} min={1} max={10} step={1} onChange={(count) => change({ count: count! })} />)}
        </div>
        {options?.lora && <Loras control={control} reloadModels={reloadModels} onSearch={onSearch} />}
      </div>
      <button className="button primary wide" title="⌘Return" disabled={!model || !form.prompt.trim()} onClick={onGenerate}>Generate</button>
    </aside>
  );
}
