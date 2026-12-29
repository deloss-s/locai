import { getVersion } from "@tauri-apps/api/app";
import { openUrl } from "@tauri-apps/plugin-opener";
import { useState, type FormEvent } from "react";
import { api, messageOf } from "./api";
import { applyTheme, savedTheme, THEMES } from "./theme";
import { ErrorBox, Page, useLoad } from "./ui";

export function GeneralPage() {
  const { value: token, setValue, error, setError } = useLoad(api.token);
  const { value: engines } = useLoad(api.engines);
  const { value: version } = useLoad(getVersion);
  const { value: preferences, setValue: setPreferences } = useLoad(api.preferences);
  const [theme, setTheme] = useState(savedTheme);
  const [text, setText] = useState("");
  const run = async (job: () => Promise<{ saved: boolean }>) => {
    try {
      setValue(await job());
      setText("");
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(() => api.saveToken(text));
  };
  return (
    <Page title="General">
      {error && <ErrorBox action="Close" onAction={() => setError(null)}>{error}</ErrorBox>}
      <section className="group">
        <h2>Theme</h2>
        <div className="buttons">
          <div className="segments" role="group" aria-label="Theme">
            {THEMES.map((name) => (
              <button
                key={name}
                aria-pressed={theme === name}
                onClick={() => {
                  applyTheme(name);
                  setTheme(name);
                }}
              >
                {name}
              </button>
            ))}
          </div>
        </div>
      </section>
      <section className="group">
        <h2>Free the memory</h2>
        <p className="note">Unload the model when nobody has used it for a while. It loads again with the next message.</p>
        <div className="buttons">
          <select
            aria-label="Unload the model after"
            value={preferences?.idle_minutes ?? 15}
            onChange={(e) => api.changePreferences(+e.target.value).then(setPreferences, (x) => setError(messageOf(x)))}
          >
            {[5, 15, 30, 60, 0].map((n) => (
              <option key={n} value={n}>{n ? `After ${n} minutes` : "Never"}</option>
            ))}
          </select>
        </div>
      </section>
      <section className="group">
        <h2>Hugging Face token</h2>
        <p className="note">
          Only needed for models that ask you to accept a license. It is kept in the macOS Keychain.{" "}
          <button className="link" onClick={() => openUrl("https://huggingface.co/settings/tokens")}>Create a token</button>
        </p>
        {token?.saved ? (
          <div className="buttons">
            <span className="state">Saved</span>
            <button className="button" onClick={() => run(api.deleteToken)}>Remove</button>
          </div>
        ) : (
          <form className="buttons" onSubmit={submit}>
            <input type="password" value={text} onChange={(e) => setText(e.target.value)} placeholder="hf_…" aria-label="Hugging Face token" />
            <button className="button" disabled={!text.trim()}>Save</button>
          </form>
        )}
      </section>
      <section className="group">
        <h2>Versions</h2>
        <dl>
          <div className="row">
            <dt>locai</dt>
            <dd>{version}</dd>
          </div>
          {Object.entries(engines ?? {}).map(([name, version]) => (
            <div className="row" key={name}>
              <dt>{name}</dt>
              <dd>{version}</dd>
            </div>
          ))}
        </dl>
      </section>
    </Page>
  );
}
