import { Search, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Kind, type Model } from "./api";
import { Confirm, disk, ErrorBox, memory, Page, Tag, useLoad } from "./ui";
import type { EngineControl } from "./useEngine";

function DeleteDialog({ model, onClose, onDone }: { model: Model; onClose: () => void; onDone: () => void }) {
  const [freed, setFreed] = useState<number | null>(null);
  useEffect(() => {
    api.deletion(model.id).then((plan) => setFreed(plan.freed_bytes), () => {});
  }, [model.id]);
  return (
    <Confirm
      title={`Delete ${model.repo.split("/")[1]}?`}
      confirm="Delete"
      danger
      onClose={onClose}
      onConfirm={async () => {
        await api.deleteModel(model.id);
        onDone();
      }}
    >
      <p>
        {model.format} {model.quant}. {freed !== null && <>This frees {disk(freed)}. </>}
        The files are removed from the disk and do not go to the Trash.
      </p>
    </Confirm>
  );
}

function LoadButton({ model, control, onLoad }: { model: Model; control: EngineControl; onLoad: (id: string) => void }) {
  const { engine } = control;
  const mine = engine.model_id === model.id;
  if (model.kind !== "text" || model.label === "Unsupported") return null;
  if (mine && engine.state === "ready")
    return <button className="button" disabled={engine.busy} onClick={control.unload}>Unload</button>;
  if (mine && engine.state === "loading") return <button className="button" onClick={control.unload}>Cancel</button>;
  return <button className="button" disabled={engine.busy} onClick={() => onLoad(model.id)}>Load</button>;
}

interface GroupProps {
  title: string;
  models: Model[];
  control: EngineControl;
  onLoad: (id: string) => void;
  onDelete: (model: Model) => void;
}

function Group({ title, models, control, onLoad, onDelete }: GroupProps) {
  const stateOf = (model: Model) => (control.engine.model_id === model.id ? control.engine.state : "none");
  return (
    <section className="group">
      <h2>{title}</h2>
      {models.length === 0 && <p className="note">No {title === "LoRA" ? title : `${title.toLowerCase()} models`} yet. Find one in Search.</p>}
      {models.map((model) => (
        <div className={`item ${stateOf(model) === "ready" ? "loaded" : ""}`} key={model.id}>
          <div className="grow">
            <p className="name">{model.repo.split("/")[1]}</p>
            <p className="facts">
              {model.repo.split("/")[0]} · {disk(model.size_bytes)}
              {model.need_bytes !== null && model.kind !== "lora" && <> · needs {memory(model.need_bytes)} of memory</>}
              {stateOf(model) === "ready" && <> · In memory</>}
              {stateOf(model) === "loading" && <> · Loading…</>}
            </p>
            {model.reason && <p className="problem">{model.reason}</p>}
          </div>
          <span className="chip">{model.format}</span>
          <span className="chip">{model.quant}</span>
          {(model.kind !== "lora" || model.reason) && <Tag label={model.label} />}
          <LoadButton model={model} control={control} onLoad={onLoad} />
          {model.source === "lmstudio" ? (
            <span className="origin" title="The app only reads this folder">LM Studio</span>
          ) : (
            <button className="icon" title="Delete" aria-label={`Delete ${model.repo}`} onClick={() => onDelete(model)}>
              <Trash2 size={16} aria-hidden />
            </button>
          )}
        </div>
      ))}
    </section>
  );
}

/** `version` changes when a download finishes, so the list is read again. */
export function InstalledPage({ version, control, onLoad }: { version: number; control: EngineControl; onLoad: (id: string) => void }) {
  const { value: models, error, reload } = useLoad(api.models);
  const [deleting, setDeleting] = useState<Model | null>(null);
  useEffect(() => {
    if (version) void reload();
  }, [version, reload]);
  const [text, setText] = useState("");
  const wanted = text.trim().toLowerCase();
  const found = (models ?? []).filter((m) => `${m.repo} ${m.format} ${m.quant}`.toLowerCase().includes(wanted));
  const groups = ([["Text", "text"], ["Image", "image"], ["LoRA", "lora"]] as [string, Kind][])
    .map(([title, kind]) => ({ title, list: found.filter((m) => m.kind === kind) }))
    .filter((g) => !wanted || g.list.length > 0);
  return (
    <Page>
      {control.problem && <ErrorBox>{control.problem}</ErrorBox>}
      {error && <ErrorBox action="Try again" onAction={reload}>{error}</ErrorBox>}
      {models && (
        <>
          <div className="search filter">
            <Search size={15} aria-hidden />
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Filter installed models" aria-label="Filter installed models" spellCheck={false} />
          </div>
          {groups.map(({ title, list }) => (
            <Group key={title} title={title} models={list} control={control} onLoad={onLoad} onDelete={setDeleting} />
          ))}
          {groups.length === 0 && <p className="note">Nothing found</p>}
        </>
      )}
      {deleting && <DeleteDialog model={deleting} onClose={() => setDeleting(null)} onDone={reload} />}
    </Page>
  );
}
