import { openUrl } from "@tauri-apps/plugin-opener";
import { Pause, Play, X } from "lucide-react";
import { useState } from "react";
import { api, messageOf, type Download } from "./api";
import { Confirm, disk, ErrorBox, Page } from "./ui";

const timeLeft = (s: number) =>
  s < 60 ? "less than a minute left" : s < 3600 ? `${Math.round(s / 60)} min left` : `${(s / 3600).toFixed(1)} h left`;

function status(d: Download): string {
  if (d.state === "completed") return `Completed · ${disk(d.total)}`;
  const progress = `${disk(d.done)} of ${disk(d.total)}`;
  if (d.state === "queued") return `Waiting in the queue · ${progress}`;
  if (d.state === "paused") return `Paused · ${progress}`;
  if (d.state === "verifying") return "Checking the files…";
  if (d.state === "failed") return progress;
  if (d.waiting_for_network) return `No connection, trying again · ${progress}`;
  return [progress, d.speed && `${disk(d.speed)}/s`, d.seconds_left !== null && timeLeft(d.seconds_left)]
    .filter(Boolean)
    .join(" · ");
}

function Row({ d, act, onCancel, onToken }: { d: Download; act: (job: () => Promise<unknown>) => void; onCancel: () => void; onToken: () => void }) {
  const running = ["queued", "downloading", "verifying"].includes(d.state);
  const percent = d.total ? (d.done / d.total) * 100 : 0;
  return (
    <div className="item">
      <div className="grow">
        <p className="name">{d.repo.split("/")[1]}</p>
        <p className="facts">
          {d.format} {d.quant} · {status(d)}
        </p>
        {d.state !== "completed" && (
          <div className="bar" role="progressbar" aria-valuenow={Math.round(percent)} aria-label={d.repo}>
            <i style={{ width: `${percent}%` }} />
          </div>
        )}
        {d.error && <p className="problem">{d.error.message}</p>}
        {d.error?.code === "needs_access" && (
          <p className="links">
            <button className="link" onClick={() => openUrl(`https://huggingface.co/${d.repo}`)}>Open the model page</button>
            <button className="link" onClick={onToken}>Add a token</button>
          </p>
        )}
      </div>
      {running && (
        <button className="icon" title="Pause" aria-label="Pause" onClick={() => act(() => api.pause(d.id))}>
          <Pause size={16} aria-hidden />
        </button>
      )}
      {(d.state === "paused" || d.state === "failed") && (
        <button className="icon" title="Resume" aria-label="Resume" onClick={() => act(() => api.resume(d.id))}>
          <Play size={16} aria-hidden />
        </button>
      )}
      <button
        className="icon"
        title={d.state === "completed" ? "Hide" : "Cancel"}
        aria-label={d.state === "completed" ? "Hide" : "Cancel"}
        onClick={() => (d.state === "completed" || d.done === 0 ? act(() => api.removeDownload(d.id)) : onCancel())}
      >
        <X size={16} aria-hidden />
      </button>
    </div>
  );
}

export function DownloadsPage({ list, refresh, onToken }: { list: Download[]; refresh: () => void; onToken: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState<Download | null>(null);
  const act = async (job: () => Promise<unknown>) => {
    try {
      await job();
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
    refresh();
  };
  return (
    <Page title="Downloads">
      {error && <ErrorBox action="Close" onAction={() => setError(null)}>{error}</ErrorBox>}
      {list.length === 0 && <p className="note">No downloads. Find a model in Discover.</p>}
      {list.map((d) => (
        <Row key={d.id} d={d} act={act} onCancel={() => setCancelling(d)} onToken={onToken} />
      ))}
      {cancelling && (
        <Confirm
          title="Cancel this download?"
          confirm="Cancel download"
          danger
          onClose={() => setCancelling(null)}
          onConfirm={async () => {
            await api.removeDownload(cancelling.id);
            refresh();
          }}
        >
          <p>The {disk(cancelling.done)} already downloaded will be deleted.</p>
        </Confirm>
      )}
    </Page>
  );
}
