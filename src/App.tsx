import { Image, MessageSquare, Settings as SettingsIcon, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Settings } from "./Settings";

type Tab = "Chat" | "Images" | "Settings";

const TABS: { name: Tab; icon: LucideIcon }[] = [
  { name: "Chat", icon: MessageSquare },
  { name: "Images", icon: Image },
  { name: "Settings", icon: SettingsIcon },
];

export function NotBuilt({ title, text }: { title: string; text: string }) {
  return (
    <div className="empty">
      <h1>{title}</h1>
      <p>{text}</p>
    </div>
  );
}

export function App() {
  const [tab, setTab] = useState<Tab>("Settings");
  return (
    <div className="app">
      <nav className="rail" aria-label="Main">
        {TABS.map(({ name, icon: Icon }) => (
          <button key={name} className={name === "Settings" ? "bottom" : ""} aria-current={tab === name ? "page" : undefined} onClick={() => setTab(name)}>
            <Icon size={19} strokeWidth={1.8} aria-hidden />
            <span>{name}</span>
          </button>
        ))}
      </nav>
      {tab === "Chat" && <NotBuilt title="Chat" text="Chat arrives in stage 3, after model downloads." />}
      {tab === "Images" && <NotBuilt title="Images" text="Image generation arrives in stage 4." />}
      {tab === "Settings" && <Settings />}
    </div>
  );
}
