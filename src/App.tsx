import { Boxes, Download, Image, MessageSquare, PanelLeft, PanelRight, Settings, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type Kind } from "./api";
import { ChatPage, useChat } from "./Chat";
import { ChatList } from "./ChatList";
import { DownloadsPage } from "./Downloads";
import { GeneralPage } from "./General";
import { HardwarePage } from "./Hardware";
import { ImagesPage } from "./Images";
import { InstalledPage } from "./Installed";
import { ModelPicker } from "./ModelPicker";
import { SearchPage } from "./SearchModels";
import { StoragePage } from "./Storage";
import { ErrorBox, Tabs, useLoad } from "./ui";
import { isRunning, useDownloads } from "./useDownloads";
import { useEngine } from "./useEngine";
import { useImages } from "./useImages";

type Page = "Chat" | "Images" | "Models" | "Downloads" | "Settings";

const MAIN: [Page, LucideIcon][] = [["Chat", MessageSquare], ["Images", Image], ["Models", Boxes]];
const MODELS = ["Installed", "Search"] as const;
const SETTINGS = ["General", "Hardware", "Storage"] as const;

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
  const [modelsTab, setModelsTab] = useState<(typeof MODELS)[number]>("Installed");
  const [settingsTab, setSettingsTab] = useState<(typeof SETTINGS)[number]>("General");
  const [kind, setKind] = useState<Kind>("text");
  const [list, setList] = useSaved("sidebar", "open");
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
  const search = useCallback((what: Kind) => {
    setKind(what);
    setModelsTab("Search");
    setPage("Models");
  }, []);
  const searchText = useCallback(() => search("text"), [search]);

  const text = (models ?? []).filter((m) => m.kind === "text");
  const usable = text.filter((m) => m.label !== "Unsupported");
  const fallback = [lastModel, control.engine.model_id].map((id) => usable.find((m) => m.id === id)).find(Boolean) ?? usable.find((m) => m.label !== "Won’t fit");
  const chat = useChat(chatId, fallback?.id ?? null, setChatId, chatsChanged);
  const model = usable.find((m) => m.id === chat.model_id);

  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      if (!e.metaKey || e.shiftKey || e.altKey || e.ctrlKey) return;
      if (e.key === "n") openChat(null);
      else if (e.key === ",") setPage("Settings");
      else return;
      e.preventDefault();
    };
    addEventListener("keydown", press);
    return () => removeEventListener("keydown", press);
  }, [openChat]);

  const waiting = downloads.list.filter(isRunning).length;
  const item = (name: Page, Icon: LucideIcon, title: string = name) => (
    <button key={name} title={title} aria-current={page === name ? "page" : undefined} onClick={() => setPage(name)}>
      <span className="mark">
        <Icon size={19} strokeWidth={1.7} aria-hidden />
        {name === "Downloads" && waiting > 0 && <span className="count" aria-label={`${waiting} active`}>{waiting}</span>}
      </span>
      {name}
    </button>
  );

  return (
    <div className="app">
      <div className="titlebar" data-tauri-drag-region>
        <div className="side" data-tauri-drag-region>
          {page === "Chat" && (
            <button className="icon" title="Show or hide the chats" aria-label="Show or hide the chats" aria-pressed={list === "open"} onClick={() => setList(list === "open" ? "closed" : "open")}>
              <PanelLeft size={16} aria-hidden />
            </button>
          )}
        </div>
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
            onSearch={searchText}
          />
        ) : (
          <span className="title" data-tauri-drag-region>{page}</span>
        )}
        <div className="side end" data-tauri-drag-region>
          {page === "Chat" && (
            <button className="icon" title="Chat settings" aria-label="Chat settings" aria-pressed={panel === "open"} onClick={() => setPanel(panel === "open" ? "closed" : "open")}>
              <PanelRight size={16} aria-hidden />
            </button>
          )}
        </div>
      </div>
      <div className="below">
        <nav className="rail" aria-label="Main">
          {MAIN.map(([name, Icon]) => item(name, Icon))}
          <span className="grow" />
          {item("Downloads", Download)}
          {item("Settings", Settings, "Settings (⌘,)")}
        </nav>
        <div className="content">
          {(page === "Chat" || page === "Images") && (control.problem || modelsError) && (
            <div className="banner">
              <ErrorBox action={modelsError ? "Try again" : undefined} onAction={reloadModels}>{modelsError ?? control.problem}</ErrorBox>
            </div>
          )}
          {page === "Chat" ? (
            <div className="conversation">
              {list === "open" && <ChatList current={chatId} version={chatsVersion} onOpen={openChat} onChanged={chatsChanged} />}
              <ChatPage control={chat} model={model} panel={panel === "open"} onSearch={searchText} />
            </div>
          ) : page === "Images" ? (
            <div className="conversation">
              <ImagesPage control={images} models={models} reloadModels={reloadModels} onSearch={search} />
            </div>
          ) : (
            <main key={`${page} ${modelsTab} ${settingsTab}`}>
              {page === "Models" && (
                <>
                  <div className="tabs"><Tabs label="Models" names={MODELS} current={modelsTab} onChange={setModelsTab} /></div>
                  {modelsTab === "Search" ? (
                    <SearchPage version={downloads.finished} kind={kind} onKind={setKind} onQueued={downloads.refresh} />
                  ) : (
                    <InstalledPage
                      version={downloads.finished}
                      control={control}
                      onLoad={(id) => {
                        setLastModel(id);
                        void control.load(id);
                      }}
                    />
                  )}
                </>
              )}
              {page === "Settings" && (
                <>
                  <div className="tabs"><Tabs label="Settings" names={SETTINGS} current={settingsTab} onChange={setSettingsTab} /></div>
                  {settingsTab === "General" ? <GeneralPage /> : settingsTab === "Hardware" ? <HardwarePage /> : <StoragePage />}
                </>
              )}
              {page === "Downloads" && (
                <DownloadsPage
                  list={downloads.list}
                  refresh={downloads.refresh}
                  onToken={() => {
                    setSettingsTab("General");
                    setPage("Settings");
                  }}
                />
              )}
            </main>
          )}
        </div>
      </div>
      {control.dialog}
    </div>
  );
}
