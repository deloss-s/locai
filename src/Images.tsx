import { revealItemInDir } from "@tauri-apps/plugin-opener";
import { save } from "@tauri-apps/plugin-dialog";
import { Check, Copy, Download, FolderOpen, RotateCcw, Trash2, TriangleAlert, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, messageOf, type ImageItem, type ImageSettings, type Model } from "./api";
import { ImageForm, useForm } from "./ImageForm";
import { Confirm, ErrorBox } from "./ui";
import { useMemoryCheck } from "./useEngine";
import { isWorking, type ImagesControl } from "./useImages";

const time = (seconds: number) => {
  const s = Math.max(1, Math.round(seconds));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
};

/** The file comes with the key in a header, so it cannot be a plain address. Small ones wait until they are on the screen. */
function Picture({ item, small }: { item: ImageItem; small?: boolean }) {
  const [url, setUrl] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const stop = new AbortController();
    let made = "";
    const load = () =>
      api.picture(item.id, small ? "small" : "file", stop.signal).then(
        (blob) => !stop.signal.aborted && setUrl((made = URL.createObjectURL(blob))),
        (e) => !stop.signal.aborted && setProblem(messageOf(e)),
      );
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      seen.disconnect();
      void load();
    });
    seen.observe(box.current!);
    return () => {
      seen.disconnect();
      stop.abort();
      if (made) URL.revokeObjectURL(made);
    };
  }, [item.id, small]);
  return (
    <div className="picture" ref={box}>
      {url && <img src={url} alt={item.prompt} draggable={false} />}
      {problem && (small ? <TriangleAlert size={16} aria-label={problem} /> : <p className="note">{problem}</p>)}
    </div>
  );
}

function stage(i: ImageItem): string {
  if (i.state === "queued") return "Waiting in the queue";
  if (i.state === "loading") return "Loading the model…";
  if (i.state === "reading" || (i.state === "drawing" && i.step === 0)) return "Reading the prompt…";
  if (i.state === "finishing") return "Finishing the picture…";
  return `Step ${i.step} of ${i.total}${i.seconds_left !== null ? ` · ${time(i.seconds_left)} left` : ""}`;
}

function Bar({ item }: { item: ImageItem }) {
  const percent = item.state === "finishing" ? 100 : item.total ? (item.step / item.total) * 100 : 0;
  return (
    <div className="bar" role="progressbar" aria-valuenow={Math.round(percent)} aria-label="Progress">
      <i style={{ width: `${percent}%` }} />
    </div>
  );
}

function Facts({ item: i }: { item: ImageItem }) {
  const parts = [
    i.model,
    `${i.width} × ${i.height}`,
    i.total ? `${i.total} steps` : null,
    i.guidance !== null ? `Guidance ${i.guidance}` : null,
    `Seed ${i.seed}`,
    ...i.loras.map((l) => `${l.name} ${l.strength}`),
    i.seconds ? time(i.seconds) : null,
  ];
  return <p className="facts">{parts.filter(Boolean).join(" · ")}</p>;
}

function CopyImage({ id, onProblem }: { id: string; onProblem: (e: unknown) => void }) {
  const [done, setDone] = useState(false);
  useEffect(() => {
    const timer = done && setTimeout(() => setDone(false), 1500);
    return () => void (timer && clearTimeout(timer));
  }, [done]);
  return (
    <button className="button" onClick={() => api.copyImage(id).then(() => setDone(true), onProblem)}>
      {done ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />} {done ? "Copied" : "Copy"}
    </button>
  );
}

interface Props {
  control: ImagesControl;
  models: Model[] | null;
  reloadModels: () => Promise<void>;
  onDiscover: () => void;
}

export function ImagesPage({ control, models, reloadModels, onDiscover }: Props) {
  const { list, refresh } = control;
  const form = useForm(models);
  const [selected, setSelected] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<ImageItem | null>(null);
  const { run, dialog } = useMemoryCheck("With this size it");
  const item = list.find((i) => i.id === selected) ?? list[0];
  const working = list.filter(isWorking);
  const fail = (e: unknown) => setProblem(messageOf(e));

  const make = async (settings: ImageSettings, count: number, replace?: string) => {
    setProblem(null);
    try {
      await run(async (force) => {
        const made = await api.makeImages({ ...settings, count, force });
        if (replace) await api.removeImage(replace);
        await refresh();
        setSelected(made[0].id);
      });
    } catch (e) {
      fail(e);
    }
  };
  const generate = () => {
    const { count, ...settings } = form.form;
    if (form.model && settings.prompt.trim()) void make({ ...settings, model_id: form.model.id, loras: form.loras }, count);
  };
  const remove = async (items: ImageItem[]) => {
    for (const i of items) await api.removeImage(i.id);
    await refresh();
  };
  const reuse = ({ model_id, prompt, negative_prompt, width, height, steps, guidance, seed, loras }: ImageItem) =>
    form.setForm((f) => ({ ...f, model_id, prompt, negative_prompt, width, height, steps, guidance, seed, loras }));
  // About half the pixels in the same shape, or nothing when it is small already.
  const smaller = ({ width, height }: ImageItem) => {
    const side = (n: number) => Math.round((n * 0.75) / 64) * 64;
    return Math.min(width, height) > 512 ? { width: side(width), height: side(height) } : null;
  };
  const saveAs = async (i: ImageItem) => {
    const path = await save({ title: "Save the picture", defaultPath: i.file!.split("/").pop(), filters: [{ name: "PNG", extensions: ["png"] }] });
    if (path) await api.saveImage(i.id, path);
  };

  return (
    <div className="conversation">
      <ImageForm control={form} reloadModels={reloadModels} onDiscover={onDiscover} onGenerate={generate} />
      <div className="middle studio">
        {problem && <div className="banner"><ErrorBox action="Close" onAction={() => setProblem(null)}>{problem}</ErrorBox></div>}
        {!item && (
          <div className="empty">
            <h1>What shall we draw?</h1>
            <p>Describe a picture on the left. Finished pictures are kept in Pictures › locai.</p>
          </div>
        )}
        {item && (
          <section className="shown" key={item.id} aria-label="Picture">
            {item.state === "done" ? (
              <Picture item={item} />
            ) : (
              <div className="empty">
                {item.state === "failed" ? (
                  <p className="problem">{item.error?.message}</p>
                ) : (
                  <>
                    <p>{stage(item)}</p>
                    <Bar item={item} />
                  </>
                )}
              </div>
            )}
            <div className="about">
              <p className="prompt">{item.prompt}</p>
              <Facts item={item} />
              <div className="buttons">
                {isWorking(item) && <button className="button" onClick={() => remove([item]).catch(fail)}><X size={14} aria-hidden /> Cancel</button>}
                {working.length > 1 && isWorking(item) && <button className="button" onClick={() => remove(working).catch(fail)}>Cancel all {working.length}</button>}
                {item.state === "failed" && item.error?.code === "out_of_memory" && (
                  <>
                    {smaller(item) && (
                      <button className="button primary" onClick={() => make({ ...item, ...smaller(item) }, 1, item.id)}>
                        Try {smaller(item)!.width} × {smaller(item)!.height}
                      </button>
                    )}
                    <button className="button" onClick={onDiscover}>Find a smaller model</button>
                  </>
                )}
                {item.state === "failed" && <button className={`button ${item.error?.code === "out_of_memory" ? "" : "primary"}`} onClick={() => make(item, 1, item.id)}>Try again</button>}
                {item.state === "done" && (
                  <>
                    <button className="button" onClick={() => saveAs(item).catch(fail)}><Download size={14} aria-hidden /> Save</button>
                    <CopyImage id={item.id} onProblem={fail} />
                    <button className="button" onClick={() => revealItemInDir(item.file!).catch(fail)}><FolderOpen size={14} aria-hidden /> Show in Finder</button>
                  </>
                )}
                {!isWorking(item) && (
                  <>
                    <button className="button" onClick={() => reuse(item)}><RotateCcw size={14} aria-hidden /> Reuse settings</button>
                    <button className="icon" title="Delete" aria-label="Delete" onClick={() => (item.file ? setDeleting(item) : remove([item]).catch(fail))}>
                      <Trash2 size={16} aria-hidden />
                    </button>
                  </>
                )}
              </div>
            </div>
          </section>
        )}
        {list.length > 0 && (
          <div className="strip" aria-label="History">
            {list.map((i) => (
              <button key={i.id} title={i.prompt} aria-label={i.prompt} aria-current={i.id === item?.id ? "true" : undefined} onClick={() => setSelected(i.id)}>
                {i.state === "done" ? <Picture item={i} small />
                : i.state === "failed" ? <TriangleAlert size={16} aria-hidden />
                : i.state === "queued" ? <span className="dot" aria-hidden />
                : <span className="percent">{i.total ? Math.round((i.step / i.total) * 100) : 0}%</span>}
              </button>
            ))}
          </div>
        )}
      </div>
      {dialog}
      {deleting && (
        <Confirm title="Delete this picture?" confirm="Delete" danger onClose={() => setDeleting(null)} onConfirm={() => remove([deleting])}>
          <p>The file is removed from the Pictures folder and does not go to the Trash.</p>
        </Confirm>
      )}
    </div>
  );
}
