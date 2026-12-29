import { open } from "@tauri-apps/plugin-dialog";
import { revealItemInDir } from "@tauri-apps/plugin-opener";
import { useState } from "react";
import { api, messageOf, type Storage } from "./api";
import { Confirm, disk, ErrorBox, Page, useLoad } from "./ui";

export function StoragePage() {
  const { value: s, setValue, error, setError, reload } = useLoad(api.storage);
  const [cleaning, setCleaning] = useState(false);
  const change = async (job: () => Promise<Storage>) => {
    try {
      setValue(await job());
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  };
  const choose = async (field: "models_dir" | "lmstudio_dir", current: string) => {
    const folder = await open({ directory: true, defaultPath: current });
    if (folder) await change(() => api.changeStorage({ [field]: folder }));
  };
  return (
    <Page title="Storage">
      {error && <ErrorBox action="Try again" onAction={reload}>{error}</ErrorBox>}
      {s && (
        <>
          <section className="group">
            <h2>Models folder</h2>
            <p className="path">{s.models_dir}</p>
            <p className="note">
              Models take {disk(s.models_bytes)}. Free on this disk: {disk(s.disk_free_bytes)}. If you choose another
              folder, models stay in the old one.
            </p>
            <div className="buttons">
              <button className="button" onClick={() => choose("models_dir", s.models_dir)}>Change…</button>
              <button className="button" onClick={() => revealItemInDir(s.models_dir)}>Show in Finder</button>
            </div>
          </section>
          <section className="group">
            <h2>LM Studio folder</h2>
            <p className="path">{s.lmstudio_dir}</p>
            <p className="note">
              {s.lmstudio_exists
                ? "Models from this folder are used in place. The app never changes or deletes them."
                : "This folder does not exist."}
            </p>
            <div className="buttons">
              <button className="button" onClick={() => change(() => api.changeStorage({ lmstudio_connected: !s.lmstudio_connected }))}>
                {s.lmstudio_connected ? "Disconnect" : "Connect"}
              </button>
              <button className="button" onClick={() => choose("lmstudio_dir", s.lmstudio_dir)}>Change…</button>
            </div>
          </section>
          <section className="group">
            <h2>Unfinished downloads</h2>
            <p className="note">
              {s.incomplete_bytes
                ? `Paused and failed downloads take ${disk(s.incomplete_bytes)}.`
                : "There are no leftovers from paused or failed downloads."}
            </p>
            <div className="buttons">
              <button className="button" disabled={!s.incomplete_bytes} onClick={() => setCleaning(true)}>Clean up…</button>
            </div>
          </section>
          {cleaning && (
            <Confirm
              title="Remove unfinished downloads?"
              confirm="Remove"
              danger
              onClose={() => setCleaning(false)}
              onConfirm={async () => setValue(await api.clean())}
            >
              <p>This frees {disk(s.incomplete_bytes)}. Active downloads go on.</p>
            </Confirm>
          )}
        </>
      )}
    </Page>
  );
}
