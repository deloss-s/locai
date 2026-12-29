import { ArrowUp, Pencil, RotateCcw, Square } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, messageOf, type Chat, type ChatSettings, type Message, type Model } from "./api";
import { ChatSettingsPanel } from "./ChatSettings";
import { CopyButton, Markdown } from "./Markdown";
import { ErrorBox } from "./ui";
import { DEFAULT_CONTEXT, useMemoryCheck } from "./useEngine";

const DEFAULTS: ChatSettings = { system_prompt: "", temperature: 0.7, top_p: 0.95, max_tokens: null, context_length: DEFAULT_CONTEXT };
const BLANK: Chat = { id: "", title: "New chat", model_id: null, settings: DEFAULTS, messages: [] };
const isActive = (m?: Message) => !!m && ["queued", "loading", "reading", "writing"].includes(m.state);

/** A chat from the server, or a blank one that is created with the first message. */
export function useChat(id: string | null, defaultModel: string | null, onCreated: (id: string) => void, onChanged: () => void) {
  const [chat, setChat] = useState<Chat>(BLANK);
  const [error, setError] = useState<string | null>(null);
  const { run, dialog } = useMemoryCheck();
  const saving = useRef<Promise<unknown>>(Promise.resolve());
  // The chat that was just created is already on the screen, there is no need to load it.
  const shown = useRef("");

  const show = useCallback((next: Chat) => {
    shown.current = next.id;
    setChat(next);
  }, []);

  useEffect(() => {
    setError(null);
    if (!id) return show(BLANK);
    if (shown.current === id) return;
    let current = true;
    api.chat(id).then(
      (c) => current && show(c),
      (e) => current && setError(messageOf(e)),
    );
    return () => void (current = false);
  }, [id, show]);

  const last = chat.messages.at(-1);
  const active = isActive(last);
  const answering = active ? last!.id : null;
  useEffect(() => {
    if (!answering) return;
    const stop = new AbortController();
    let first = true;
    const change = (line: Message) => {
      const whole = first; // the first line has the whole text, the next ones only what is new
      first = false;
      setChat((c) => ({
        ...c,
        messages: c.messages.map((m) =>
          m.id !== line.id ? m
          : whole ? line
          : { ...line, content: m.content + line.content, thinking: m.thinking + line.thinking },
        ),
      }));
    };
    const finish = () => {
      if (stop.signal.aborted) return;
      // Also covers an answer that ended before we began to listen.
      api.chat(shown.current).then((c) => !stop.signal.aborted && setChat(c), (e) => setError(messageOf(e)));
      onChanged();
    };
    api.live(chat.id, stop.signal, change).then(finish, finish);
    return () => stop.abort();
  }, [answering, chat.id, onChanged]);

  const model_id = chat.model_id ?? defaultModel;
  const change = (values: { model_id?: string; settings?: Partial<ChatSettings> }) => {
    setChat((c) => ({ ...c, ...values, settings: { ...c.settings, ...values.settings } }));
    if (chat.id) saving.current = saving.current.then(() => api.changeChat(chat.id, values)).catch((e) => setError(messageOf(e)));
  };

  const answer = async (ask: { text?: string; replace?: string }) => {
    setError(null);
    try {
      await saving.current;
      let target = chat.id;
      if (!target) {
        const created = await api.createChat(model_id, chat.settings);
        target = created.id;
        show(created);
        onCreated(target);
      } else if (!chat.model_id && model_id) await api.changeChat(target, { model_id });
      await run(async (force) => {
        const next = await api.answer(target, { ...ask, force });
        if (shown.current === target) setChat(next);
        onChanged();
      });
      return true;
    } catch (e) {
      setError(messageOf(e));
      return false;
    }
  };
  const stop = () => api.stop(chat.id).then((c) => shown.current === c.id && setChat(c), (e) => setError(messageOf(e)));
  return { chat, model_id, active, error, dialog, change, answer, stop, clearError: () => setError(null) };
}

type Control = ReturnType<typeof useChat>;

function Progress({ message }: { message: Message }) {
  const text = {
    queued: "Waiting: the model is busy",
    loading: "Loading the model…",
    reading: `Reading the chat…${message.progress ? ` ${Math.round(message.progress * 100)}%` : ""}`,
  }[message.state as string];
  return text ? <p className="progress"><span className="dot wait" aria-hidden /> {text}</p> : null;
}

function Facts({ message: m }: { message: Message }) {
  const parts = [
    m.speed ? `${m.speed.toFixed(1)} tokens/s` : null,
    m.tokens ? `${m.tokens.toLocaleString("en-US")} tokens` : null,
    m.state === "stopped" ? "Stopped" : null,
    m.end === "length" ? "Max tokens reached" : null,
    m.end === "context" ? "The context is full" : null,
  ].filter(Boolean);
  return <span className="facts">{parts.join(" · ")}</span>;
}

function Answer({ message: m, busy, onRepeat, onSmaller }: { message: Message; busy: boolean; onRepeat: () => void; onSmaller: () => void }) {
  const working = isActive(m);
  return (
    <article className="message assistant">
      {m.model && <p className="author">{m.model}</p>}
      <Progress message={m} />
      {m.thinking && (
        <details className="thinking" open={working && !m.content}>
          <summary>{working && !m.content ? "Thinking…" : "Thoughts"}</summary>
          <p>{m.thinking}</p>
        </details>
      )}
      {m.content && <Markdown text={m.content} />}
      {m.error && (
        <ErrorBox action={m.error.code === "out_of_memory" ? "Find a smaller model" : undefined} onAction={onSmaller}>
          {m.error.message}
        </ErrorBox>
      )}
      {!working && (
        <footer>
          <button className="icon small" title="Regenerate" aria-label="Regenerate" disabled={busy} onClick={onRepeat}>
            <RotateCcw size={14} aria-hidden />
          </button>
          {m.content && <CopyButton text={() => m.content} />}
          <Facts message={m} />
        </footer>
      )}
    </article>
  );
}

function Question({ message: m, busy, isLast, onEdit }: { message: Message; busy: boolean; isLast: boolean; onEdit: (text: string) => Promise<boolean> }) {
  const [text, setText] = useState<string | null>(null);
  if (text !== null)
    return (
      <article className="message user editing">
        <textarea autoFocus rows={Math.min(12, text.split("\n").length + 1)} value={text} aria-label="Edit message" onChange={(e) => setText(e.target.value)} />
        <footer>
          {!isLast && <span className="facts grow">Everything below this message will be replaced</span>}
          <button className="button" onClick={() => setText(null)}>Cancel</button>
          <button className="button primary" disabled={busy || !text.trim()} onClick={async () => (await onEdit(text)) && setText(null)}>
            Send
          </button>
        </footer>
      </article>
    );
  return (
    <article className="message user">
      <p className="bubble">{m.content}</p>
      <footer>
        <button className="icon small" title="Edit" aria-label="Edit" disabled={busy} onClick={() => setText(m.content)}>
          <Pencil size={14} aria-hidden />
        </button>
        <CopyButton text={() => m.content} />
      </footer>
    </article>
  );
}

// Unsent texts survive a visit to another page or chat.
const drafts = new Map<string, string>();

function Composer({ control, hasModel }: { control: Control; hasModel: boolean }) {
  const { chat, active } = control;
  const [text, setText] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    setText(drafts.get(chat.id) ?? "");
    field.current?.focus();
  }, [chat.id]);
  useLayoutEffect(() => {
    const e = field.current!;
    e.style.height = "0";
    e.style.height = `${Math.min(220, e.scrollHeight)}px`;
  }, [text]);
  const write = (value: string) => {
    setText(value);
    drafts.set(chat.id, value);
  };
  const send = async () => {
    if (active || !hasModel || !text.trim()) return;
    const sent = text;
    write("");
    if (!(await control.answer({ text: sent }))) write(sent);
  };
  return (
    <div className="composer">
      <textarea
        ref={field}
        rows={1}
        value={text}
        placeholder={hasModel ? "Send a message to the model…" : "Select a model first"}
        aria-label="Message"
        onChange={(e) => write(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
          e.preventDefault();
          void send();
        }}
      />
      <div className="line">
        <span className="facts">Shift+Return for a new line</span>
        {active ? (
          <button className="button" onClick={control.stop}>
            <Square size={12} fill="currentColor" aria-hidden /> Stop
          </button>
        ) : (
          <button className="button primary" disabled={!hasModel || !text.trim()} onClick={send}>
            <ArrowUp size={14} aria-hidden /> Send
          </button>
        )}
      </div>
    </div>
  );
}

export function ChatPage({ control, model, panel, onDiscover }: { control: Control; model: Model | undefined; panel: boolean; onDiscover: () => void }) {
  const { chat, active, answer } = control;
  const scroller = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  // Follow the answer, unless the user has scrolled up to read.
  useLayoutEffect(() => {
    atEnd.current = true;
  }, [chat.id, chat.messages.length]);
  useLayoutEffect(() => {
    if (atEnd.current) scroller.current!.scrollTop = scroller.current!.scrollHeight;
  }, [chat.messages]);
  return (
    <div className="conversation">
      <div className="middle">
        <div
          className="messages"
          ref={scroller}
          onScroll={(e) => {
            const { scrollHeight, scrollTop, clientHeight } = e.currentTarget;
            atEnd.current = scrollHeight - scrollTop - clientHeight < 60;
          }}
        >
          {chat.messages.length === 0 && (
            <div className="empty">
              <h1>{model ? "What shall we talk about?" : "No model selected"}</h1>
              {model ? <p>The model runs on this Mac. Nothing leaves it.</p> : <button className="button" onClick={onDiscover}>Find a model</button>}
            </div>
          )}
          {chat.messages.map((m, i) =>
            m.role === "user" ? (
              <Question key={m.id} message={m} busy={active} isLast={i >= chat.messages.length - 2} onEdit={(text) => answer({ text, replace: m.id })} />
            ) : (
              <Answer key={m.id} message={m} busy={active} onRepeat={() => answer({ replace: m.id })} onSmaller={onDiscover} />
            ),
          )}
        </div>
        <div className="bottom">
          {control.error && <ErrorBox action="Close" onAction={control.clearError}>{control.error}</ErrorBox>}
          <Composer control={control} hasModel={!!model} />
        </div>
      </div>
      {panel && <ChatSettingsPanel settings={chat.settings} limit={model?.context_length ?? null} onChange={(settings) => control.change({ settings })} />}
      {control.dialog}
    </div>
  );
}
