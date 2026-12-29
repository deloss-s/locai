import { Pencil, Pin, PinOff, Search, SquarePen, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type ChatItem } from "./api";
import { Confirm, useLoad } from "./ui";

interface Props {
  current: string | null;
  version: number;
  onOpen: (id: string | null) => void;
  onChanged: () => void;
}

export function ChatList({ current, version, onOpen, onChanged }: Props) {
  const [text, setText] = useState("");
  const { value: chats, reload } = useLoad(useCallback(() => api.chats(text), [text]));
  const [renaming, setRenaming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<ChatItem | null>(null);
  useEffect(() => void reload(), [version, reload]);
  // An answer may end while its chat is not on the screen, and then nobody else reports it.
  const answering = chats?.some((c) => c.active);
  useEffect(() => {
    if (!answering) return;
    const timer = setInterval(reload, 2000);
    return () => clearInterval(timer);
  }, [answering, reload]);

  const rename = async (chat: ChatItem, title: string) => {
    setRenaming(null);
    if (!title.trim() || title === chat.title) return;
    await api.changeChat(chat.id, { title });
    onChanged();
  };

  const pin = async (chat: ChatItem) => {
    await api.changeChat(chat.id, { pinned: !chat.pinned });
    onChanged();
  };
  const groups = [
    { title: "Pinned", list: chats?.filter((c) => c.pinned) ?? [] },
    { title: "Recent", list: chats?.filter((c) => !c.pinned) ?? [] },
  ].filter((g) => g.list.length > 0);

  return (
    <aside className="panel left chats" aria-label="Chats">
      <header>
        <h2>Chats</h2>
        <button className="icon small" title="New chat (⌘N)" aria-label="New chat" onClick={() => onOpen(null)}>
          <SquarePen size={15} aria-hidden />
        </button>
      </header>
      <div className="search">
        <Search size={13} aria-hidden />
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Search" aria-label="Search chats" spellCheck={false} />
      </div>
      <div className="list">
        {chats?.length === 0 && <p className="facts">{text ? "Nothing found" : "No chats yet"}</p>}
        {groups.map(({ title, list }) => (
          <section key={title}>
            {groups[0].title === "Pinned" && <h3>{title}</h3>}
            {list.map((chat) => (
              <div key={chat.id} className="chat" aria-current={chat.id === current ? "page" : undefined}>
                {renaming === chat.id ? (
                  <input
                    autoFocus
                    defaultValue={chat.title}
                    aria-label="Chat name"
                    onFocus={(e) => e.target.select()}
                    onBlur={(e) => rename(chat, e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") e.currentTarget.blur();
                      if (e.key === "Escape") setRenaming(null);
                    }}
                  />
                ) : (
                  <>
                    <button className="open" title={chat.title} onClick={() => onOpen(chat.id)} onDoubleClick={() => setRenaming(chat.id)}>
                      {chat.active && <span className="dot wait" aria-label="Answering" />}
                      {chat.title}
                    </button>
                    <button className={`icon small ${chat.pinned ? "pinned" : ""}`} title={chat.pinned ? "Unpin" : "Pin"} aria-label={`${chat.pinned ? "Unpin" : "Pin"} ${chat.title}`} onClick={() => pin(chat)}>
                      {chat.pinned ? <PinOff size={13} aria-hidden /> : <Pin size={13} aria-hidden />}
                    </button>
                    <button className="icon small" title="Rename" aria-label={`Rename ${chat.title}`} onClick={() => setRenaming(chat.id)}>
                      <Pencil size={13} aria-hidden />
                    </button>
                    <button className="icon small" title="Delete" aria-label={`Delete ${chat.title}`} onClick={() => setDeleting(chat)}>
                      <Trash2 size={13} aria-hidden />
                    </button>
                  </>
                )}
              </div>
            ))}
          </section>
        ))}
      </div>
      {deleting && (
        <Confirm
          title="Delete this chat?"
          confirm="Delete"
          danger
          onClose={() => setDeleting(null)}
          onConfirm={async () => {
            await api.deleteChat(deleting.id);
            if (deleting.id === current) onOpen(null);
            onChanged();
          }}
        >
          <p>“{deleting.title}” will be deleted for good.</p>
        </Confirm>
      )}
    </aside>
  );
}
