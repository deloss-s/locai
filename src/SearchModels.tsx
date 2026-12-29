import { openUrl } from "@tauri-apps/plugin-opener";
import { Download as DownloadIcon, ExternalLink, Search } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError, messageOf, type Entry, type Kind, type Offer, type Warning } from "./api";
import { Confirm, disk, ErrorBox, memory, Page, Tag, useLoad } from "./ui";

type Ask = { offer: Offer; warnings: Warning[] };

function WarningText({ warning }: { warning: Warning }) {
  return warning.code === "wont_fit" ? (
    <p>
      This model needs about {memory(warning.need_bytes)} of memory, and models can use {memory(warning.budget_bytes)}{" "}
      on this Mac. It will probably fail to load.
    </p>
  ) : (
    <p>Only {disk(warning.left_bytes)} of disk space will be left.</p>
  );
}

function Card({ entry, onDownload }: { entry: Entry; onDownload: (offer: Offer) => Promise<void> }) {
  const [index, setIndex] = useState(entry.suggested ?? 0);
  const [busy, setBusy] = useState(false);
  const offer = entry.variants[index];
  const state = offer?.installed ? "Downloaded" : offer?.download_state ? "In Downloads" : null;
  const repo = offer?.repo ?? `${entry.author}/${entry.title}`;
  return (
    <article className="card">
      <div className="top">
        <div className="grow">
          <p className="name">{entry.title}</p>
          <p className="facts">
            {entry.note ?? entry.author}
          </p>
          <p className="facts">
            {entry.license && <>License: {entry.license === "other" ? "special terms, see the page" : entry.license}</>}
            {entry.gated && <> · You must accept it on Hugging Face first</>}
          </p>
        </div>
        {(entry.kind !== "lora" || offer?.reason) && <Tag label={offer?.label ?? "Unsupported"} />}
        <button className="icon" title="Open on Hugging Face" aria-label={`Open ${entry.title} on Hugging Face`} onClick={() => openUrl(`https://huggingface.co/${repo}`)}>
          <ExternalLink size={15} aria-hidden />
        </button>
      </div>
      {(offer?.reason ?? entry.reason) && <p className="problem">{offer?.reason ?? entry.reason}</p>}
      {offer && (
        <div className="choice">
          <select value={index} onChange={(e) => setIndex(+e.target.value)} aria-label={`Version of ${entry.title}`}>
            {entry.variants.map((v, i) => (
              <option key={`${v.repo}#${v.file}`} value={i}>
                {v.format} {v.quant} · {disk(v.size_bytes)}{entry.kind === "lora" ? "" : ` · ${v.label}`}
              </option>
            ))}
          </select>
          <span className="facts grow">
            {offer.need_bytes !== null && entry.kind !== "lora" && (
              <>
                {offer.measured ? "Memory:" : "Memory: about"} {memory(offer.need_bytes)}
              </>
            )}
          </span>
          {state ? (
            <span className="state">{state}</span>
          ) : (
            <button
              className="button"
              disabled={busy || offer.label === "Unsupported"}
              onClick={async () => {
                setBusy(true);
                await onDownload(offer);
                setBusy(false);
              }}
            >
              <DownloadIcon size={14} aria-hidden /> Download
            </button>
          )}
        </div>
      )}
    </article>
  );
}

interface Props {
  version: number;
  kind: Kind;
  onKind: (kind: Kind) => void;
  onQueued: () => void;
}

export function SearchPage({ version, kind, onKind, onQueued }: Props) {
  const [all, setAll] = useState(false);
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const load = useCallback(() => (query ? api.search(query, kind) : api.discover()), [query, kind]);
  const { value: entries, setValue, error, busy, reload } = useLoad(load);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (version) void reload();
  }, [version, reload]);
  useEffect(() => setValue(null), [query, kind, setValue]);

  const start = async (offer: Offer, confirmed: string[]) => {
    await api.download(offer.repo, offer.file, confirmed);
    setProblem(null);
    onQueued();
    void reload();
  };
  const download = async (offer: Offer) => {
    try {
      await start(offer, []);
    } catch (e) {
      if (e instanceof ApiError && e.code === "confirm") setAsk({ offer, warnings: e.warnings });
      else setProblem(messageOf(e));
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setProblem(null);
    if (text.trim() === query) void reload();
    setQuery(text.trim());
  };

  // A link shows its model whatever the tab says; the catalog holds all kinds.
  const shown = (entries ?? []).filter((e) => {
    if (query) return true;
    if (e.kind !== kind) return false;
    return all || e.variants[e.suggested ?? 0]?.label === "Recommended";
  });

  return (
    <Page>
      <form className="search" onSubmit={submit}>
        <Search size={15} aria-hidden />
        <input
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            if (!e.target.value) setQuery("");
          }}
          placeholder="Search Hugging Face or paste a model link"
          aria-label="Search Hugging Face or paste a model link"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
        />
        <button className="button" disabled={!text.trim()}>Search</button>
      </form>
      <div className="filters">
        <div className="segments" role="group" aria-label="Kind">
          {(["text", "image", "lora"] as const).map((k) => (
            <button key={k} aria-pressed={kind === k} onClick={() => onKind(k)}>
              {{ text: "Text", image: "Image", lora: "LoRA" }[k]}
            </button>
          ))}
        </div>
        {!query && (
          <div className="segments" role="group" aria-label="Filter">
            <button aria-pressed={!all} onClick={() => setAll(false)}>Recommended</button>
            <button aria-pressed={all} onClick={() => setAll(true)}>All</button>
          </div>
        )}
      </div>
      {problem && <ErrorBox action="Close" onAction={() => setProblem(null)}>{problem}</ErrorBox>}
      {error && <ErrorBox action="Try again" onAction={reload}>{error}</ErrorBox>}
      {!entries && busy && <p className="note">{query ? "Searching…" : "Loading…"}</p>}
      {entries && !error && shown.length === 0 && (
        <p className="note">{query ? "Nothing found." : "Nothing here is comfortable for this Mac. Look in All."}</p>
      )}
      {shown.map((entry) => (
        <Card key={`${entry.author}/${entry.title}`} entry={entry} onDownload={download} />
      ))}
      {ask && (
        <Confirm
          title="Download anyway?"
          confirm="Download"
          onClose={() => setAsk(null)}
          onConfirm={() => start(ask.offer, ask.warnings.map((w) => w.code))}
        >
          {ask.warnings.map((w) => <WarningText key={w.code} warning={w} />)}
        </Confirm>
      )}
    </Page>
  );
}
