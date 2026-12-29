import {
  Boxes, Compass, Download, HardDrive, Image, MemoryStick, MessageSquare, PanelLeft, PanelRight, Settings, SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { ChatPage, useChat } from "./Chat";
import { ChatList } from "./ChatList";
import { DiscoverPage } from "./Discover";
import { DownloadsPage } from "./Downloads";
import { GeneralPage } from "./General";
import { HardwarePage } from "./Hardware";
import { ImagesPage } from "./Images";
import { ModelPicker } from "./ModelPicker";
import { ModelsPage } from "./Models";
import { StoragePage } from "./Storage";
import { ErrorBox, useLoad } from "./ui";
import { isRunning, useDownloads } from "./useDownloads";
import { useEngine } from "./useEngine";
import { useImages } from "./useImages";

type Page = "Chat" | "Images" | "Models" | "Discover" | "Downloads" | "Hardware" | "Storage" | "General";

const MAIN: [Page, LucideIcon][] = [["Chat", MessageSquare], ["Images", Image], ["Models", Boxes], ["Discover", Compass]];
const SETTINGS: [Page, LucideIcon][] = [["Hardware", MemoryStick], ["Storage", HardDrive], ["General", SlidersHorizontal]];

/** A setting of the window itself, kept between launches. */
function useSaved(key: string, initial: string) {
  const [value, setValue] = useState(() => localStorage.getItem(key) ?? initial);
  useEffect(() => localStorage.setItem(key, value), [key, value]);
  return [value, setValue] as const;
}

export function App() {
  const [page, setPage] = useState<Page>("Chat");
  const [chatId, setChatId] = useState<string | null>(null);
  const [chatsVersion, setChatsVersion] = useState(0);
  const [sidebar, setSidebar] = useSaved("sidebar", "open");
  const [panel, setPanel] = useSaved("panel", "open");
  const [lastModel, setLastModel] = useSaved("model", "");
  const downloads = useDownloads();
  const control = useEngine();
  const images = useImages();
  const { value: models, error: modelsError, reload: reloadModels } = useLoad(api.models);

  // The list may have changed on another page or in the LM Studio folder.
  useEffect(() => void reloadModels(), [page, downloads.finished, reloadModels]);

  const chatsChanged = useCallback(() => setChatsVersion((n) => n + 1), []);
  const openChat = useCallback((id: string | null) => {
    setChatId(id);
    setPage("Chat");
  }, []);

  const text = (models ?? []).filter((m) => m.kind === "text");
  const usable = text.filter((m) => m.label !== "Unsupported");
  const fallback = [lastModel, control.engine.model_id].map((id) => usable.find((m) => m.id === id)).find(Boolean) ?? usable.find((m) => m.label !== "Won’t fit");
  const chat = useChat(chatId, fallback?.id ?? null, setChatId, chatsChanged);
  const model = usable.find((m) => m.id === chat.model_id);

  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      if (!e.metaKey || e.shiftKey || e.altKey || e.ctrlKey) return;
      if (e.key === "n") openChat(null);
      else if (e.key === ",") setPage("General");
      else return;
      e.preventDefault();
    };
    addEventListener("keydown", press);
    return () => removeEventListener("keydown", press);
  }, [openChat]);

  const waiting = downloads.list.filter(isRunning).length;
  const inSettings = SETTINGS.some(([name]) => name === page);
  const item = ([name, Icon]: [Page, LucideIcon]) => (
    <button key={name} aria-current={page === name ? "page" : undefined} onClick={() => setPage(name)}>
      <Icon size={15} strokeWidth={1.8} aria-hidden />
      {name}
    </button>
  );
  const toggle = (
    <button className="icon" title="Show or hide the sidebar" aria-label="Show or hide the sidebar" onClick={() => setSidebar(sidebar === "open" ? "closed" : "open")}>
      <PanelLeft size={16} aria-hidden />
    </button>
  );

  return (
    <div className="app">
      {sidebar === "open" && (
        <div className="sidebar">
          <div className="titlebar" data-tauri-drag-region>{toggle}</div>
          <nav className="nav" aria-label="Main">{MAIN.map(item)}</nav>
          {inSettings ? (
            <nav className="nav section" aria-label="Settings">
              <h2>Settings</h2>
              {SETTINGS.map(item)}
            </nav>
          ) : (
            <ChatList current={page === "Chat" ? chatId : null} version={chatsVersion} onOpen={openChat} onChanged={chatsChanged} />
          )}
          <div className="foot">
            <button className="icon" title="Settings (⌘,)" aria-label="Settings" aria-current={inSettings ? "page" : undefined} onClick={() => setPage("General")}>
              <Settings size={16} aria-hidden />
            </button>
          </div>
        </div>
      )}
      <div className="content">
        <div className={`titlebar ${sidebar === "open" ? "" : "alone"}`} data-tauri-drag-region>
          <div className="side" data-tauri-drag-region>{sidebar !== "open" && toggle}</div>
          {page === "Chat" ? (
            <ModelPicker
              models={text}
              selected={model?.id ?? null}
              context={chat.chat.settings.context_length}
              control={control}
              onSelect={(id) => {
                setLastModel(id);
                chat.change({ model_id: id });
              }}
              onDiscover={() => setPage("Discover")}
            />
          ) : (
            <span className="title" data-tauri-drag-region>{page}</span>
          )}
          <div className="side end" data-tauri-drag-region>
            <button className="icon" title="Downloads" aria-label={`Downloads${waiting ? `, ${waiting} active` : ""}`} aria-current={page === "Downloads" ? "page" : undefined} onClick={() => setPage("Downloads")}>
              <Download size={16} aria-hidden />
              {waiting > 0 && <span className="count">{waiting}</span>}
            </button>
            {page === "Chat" && (
              <button className="icon" title="Chat settings" aria-label="Chat settings" aria-pressed={panel === "open"} onClick={() => setPanel(panel === "open" ? "closed" : "open")}>
                <PanelRight size={16} aria-hidden />
              </button>
            )}
          </div>
        </div>
        {(page === "Chat" || page === "Images") && (control.problem || modelsError) && (
          <div className="banner">
            <ErrorBox action={modelsError ? "Try again" : undefined} onAction={reloadModels}>{modelsError ?? control.problem}</ErrorBox>
          </div>
        )}
        {page === "Chat" ? (
          <ChatPage control={chat} model={model} panel={panel === "open"} onDiscover={() => setPage("Discover")} />
        ) : page === "Images" ? (
          <ImagesPage control={images} models={models} reloadModels={reloadModels} onDiscover={() => setPage("Discover")} />
        ) : (
          <main key={page}>
            {page === "Models" && (
              <ModelsPage
                version={downloads.finished}
                control={control}
                onLoad={(id) => {
                  setLastModel(id);
                  void control.load(id);
                }}
              />
            )}
            {page === "Discover" && <DiscoverPage version={downloads.finished} onQueued={downloads.refresh} />}
            {page === "Downloads" && <DownloadsPage list={downloads.list} refresh={downloads.refresh} onToken={() => setPage("General")} />}
            {page === "Hardware" && <HardwarePage />}
            {page === "Storage" && <StoragePage />}
            {page === "General" && <GeneralPage />}
          </main>
        )}
      </div>
      {control.dialog}
    </div>
  );
}
