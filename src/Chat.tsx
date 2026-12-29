import { ArrowDown, ArrowUp, Pencil, RotateCcw, Square } from "lucide-react";
import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, messageOf, type Chat, type ChatSettings, type Message, type Model } from "./api";
import { ChatSettingsPanel } from "./ChatSettings";
import { CopyButton, Markdown } from "./Markdown";
import { ErrorBox } from "./ui";
import { DEFAULT_CONTEXT, useMemoryCheck } from "./useEngine";
import { useFollow } from "./useFollow";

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
  /** The answer on the screen has ended: takes its final state from the server. */
  const finished = useCallback(() => {
    const id = shown.current;
    api.chat(id).then((c) => shown.current === id && setChat(c), (e) => setError(messageOf(e)));
    onChanged();
  }, [onChanged]);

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
  return { chat, model_id, active, error, dialog, change, answer, stop, finished, clearError: () => setError(null) };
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

const Paragraph = memo(({ text }: { text: string }) => <p>{text}</p>);

interface AnswerProps {
  message: Message;
  busy: boolean;
  onRepeat: (id: string) => void;
  onSmaller: () => void;
}

const Answer = memo(({ message: m, busy, onRepeat, onSmaller }: AnswerProps) => {
  const working = isActive(m);
  return (
    <article className="message assistant">
      {m.model && <p className="author">{m.model}</p>}
      <Progress message={m} />
      {m.thinking && (
        <details className="thinking" open={working && !m.content}>
          <summary>{working && !m.content ? "Thinking…" : "Thoughts"}</summary>
          {m.thinking.split(/\n{2,}/).map((text, i) => <Paragraph key={i} text={text} />)}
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
          <button className="icon small" title="Regenerate" aria-label="Regenerate" disabled={busy} onClick={() => onRepeat(m.id)}>
            <RotateCcw size={14} aria-hidden />
          </button>
          {m.content && <CopyButton text={() => m.content} />}
          <Facts message={m} />
        </footer>
      )}
    </article>
  );
});

/** Listens to an unfinished answer by itself, so that new words redraw only this message and not the whole window. */
function LiveAnswer({ chat, onFinish, ...props }: AnswerProps & { chat: string; onFinish: () => void }) {
  const { id } = props.message;
  const active = isActive(props.message);
  const [now, setNow] = useState(props.message);
  useEffect(() => {
    if (!active) return;
    const stop = new AbortController();
    let whole: Message | null = null; // the first line has the whole text, the next ones only what is new
    let frame = 0;
    const change = (line: Message) => {
      whole = whole ? { ...line, content: whole.content + line.content, thinking: whole.thinking + line.thinking } : line;
      frame ||= requestAnimationFrame(() => {
        frame = 0;
        setNow(whole!);
      });
    };
    // Also covers an answer that ended before we began to listen.
    const finish = () => stop.signal.aborted || onFinish();
    api.live(chat, stop.signal, change).then(finish, finish);
    return () => {
      stop.abort();
      cancelAnimationFrame(frame);
    };
  }, [chat, id, active, onFinish]);
  return <Answer {...props} message={active ? now : props.message} />;
}

interface QuestionProps {
  message: Message;
  busy: boolean;
  isLast: boolean;
  onEdit: (id: string, text: string) => Promise<boolean>;
}

const Question = memo(({ message: m, busy, isLast, onEdit }: QuestionProps) => {
  const [text, setText] = useState<string | null>(null);
  if (text !== null)
    return (
      <article className="message user editing">
        <textarea autoFocus rows={Math.min(12, text.split("\n").length + 1)} value={text} aria-label="Edit message" onChange={(e) => setText(e.target.value)} />
        <footer>
          {!isLast && <span className="facts grow">Everything below this message will be replaced</span>}
          <button className="button" onClick={() => setText(null)}>Cancel</button>
          <button className="button primary" disabled={busy || !text.trim()} onClick={async () => (await onEdit(m.id, text)) && setText(null)}>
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
});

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

interface PageProps {
  control: Control;
  model: Model | undefined;
  panel: boolean;
  onSearch: () => void;
}

export function ChatPage({ control, model, panel, onSearch }: PageProps) {
  const { chat, active, finished } = control;
  const { box, inner, away, toEnd } = useFollow(`${chat.id} ${chat.messages.at(-1)?.id}`);
  // The same functions all the time, so that finished messages are not drawn again.
  const current = useRef(control);
  current.current = control;
  const edit = useCallback((replace: string, text: string) => current.current.answer({ text, replace }), []);
  const repeat = useCallback((replace: string) => void current.current.answer({ replace }), []);
  return (
    <>
      <div className="middle">
        <div className="messages" ref={box}>
          <div className="thread" ref={inner}>
            {chat.messages.length === 0 && (
              <div className="empty">
                <h1>{model ? "What shall we talk about?" : "No model selected"}</h1>
                {model ? <p>The model runs on this Mac. Nothing leaves it.</p> : <button className="button" onClick={onSearch}>Find a model</button>}
              </div>
            )}
            {chat.messages.map((m, i) =>
              m.role === "user" ? (
                <Question key={m.id} message={m} busy={active} isLast={i >= chat.messages.length - 2} onEdit={edit} />
              ) : (
                <LiveAnswer key={m.id} chat={chat.id} message={m} busy={active} onFinish={finished} onRepeat={repeat} onSmaller={onSearch} />
              ),
            )}
          </div>
        </div>
        <div className="bottom">
          {away && (
            <button className="latest" title="To the latest" aria-label="To the latest" onClick={toEnd}>
              <ArrowDown size={16} aria-hidden />
            </button>
          )}
          {control.error && <ErrorBox action="Close" onAction={control.clearError}>{control.error}</ErrorBox>}
          <Composer control={control} hasModel={!!model} />
        </div>
      </div>
      {panel && <ChatSettingsPanel settings={chat.settings} limit={model?.context_length ?? null} onChange={(settings) => control.change({ settings })} />}
      {control.dialog}
    </>
  );
}
