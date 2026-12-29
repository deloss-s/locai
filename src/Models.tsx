import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Kind, type Model } from "./api";
import { Confirm, disk, ErrorBox, memory, Page, Tag, useLoad } from "./ui";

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

function Group({ title, models, onDelete }: { title: string; models: Model[]; onDelete: (model: Model) => void }) {
  return (
    <section className="group">
      <h2>{title}</h2>
      {models.length === 0 && <p className="note">No {title.toLowerCase()} models yet. Find one in Discover.</p>}
      {models.map((model) => (
        <div className="item" key={model.id}>
          <div className="grow">
            <p className="name">{model.repo.split("/")[1]}</p>
            <p className="facts">
              {model.repo.split("/")[0]} · {model.format} {model.quant} · {disk(model.size_bytes)}
              {model.need_bytes !== null && <> · needs {memory(model.need_bytes)} of memory</>}
            </p>
            {model.reason && <p className="problem">{model.reason}</p>}
          </div>
          <Tag label={model.label} />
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
export function ModelsPage({ version }: { version: number }) {
  const { value: models, error, reload } = useLoad(api.models);
  const [deleting, setDeleting] = useState<Model | null>(null);
  useEffect(() => {
    if (version) void reload();
  }, [version, reload]);
  const of = (kind: Kind) => (models ?? []).filter((m) => m.kind === kind);
  return (
    <Page title="Models">
      {error && <ErrorBox action="Try again" onAction={reload}>{error}</ErrorBox>}
      {models && (
        <>
          <Group title="Text" models={of("text")} onDelete={setDeleting} />
          <Group title="Image" models={of("image")} onDelete={setDeleting} />
        </>
      )}
      {deleting && <DeleteDialog model={deleting} onClose={() => setDeleting(null)} onDone={reload} />}
    </Page>
  );
}
