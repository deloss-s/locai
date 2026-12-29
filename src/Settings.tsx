import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Download } from "./api";
import { DiscoverPage } from "./Discover";
import { DownloadsPage } from "./Downloads";
import { GeneralPage } from "./General";
import { HardwarePage } from "./Hardware";
import { ModelsPage } from "./Models";
import { StoragePage } from "./Storage";

const SECTIONS = ["Models", "Discover", "Downloads", "Hardware", "Storage", "General"] as const;
type Section = (typeof SECTIONS)[number];

const isActive = (d: Download) => ["queued", "downloading", "verifying"].includes(d.state);

/** The queue, read every second while something is downloading. `finished` grows when a model becomes ready. */
function useDownloads() {
  const [list, setList] = useState<Download[]>([]);
  const [finished, setFinished] = useState(0);
  const completed = useRef<Set<string> | null>(null);
  const refresh = useCallback(async () => {
    try {
      const next = await api.downloads();
      const ready = new Set(next.filter((d) => d.state === "completed").map((d) => d.id));
      if (completed.current && [...ready].some((id) => !completed.current!.has(id))) setFinished((n) => n + 1);
      completed.current = ready;
      setList(next);
    } catch {
      // Every page shows its own connection errors.
    }
  }, []);
  const active = list.some(isActive);
  useEffect(() => {
    void refresh();
    const timer = setInterval(refresh, active ? 1000 : 5000);
    return () => clearInterval(timer);
  }, [active, refresh]);
  return { list, finished, refresh };
}

export function Settings() {
  const [section, setSection] = useState<Section>("Models");
  const { list, finished, refresh } = useDownloads();
  const waiting = list.filter(isActive).length;
  return (
    <div className="settings">
      <nav className="sections" aria-label="Settings">
        {SECTIONS.map((name) => (
          <button key={name} aria-current={section === name ? "page" : undefined} onClick={() => setSection(name)}>
            {name}
            {name === "Downloads" && waiting > 0 && <span className="count">{waiting}</span>}
          </button>
        ))}
      </nav>
      <main key={section}>
        {section === "Models" && <ModelsPage version={finished} />}
        {section === "Discover" && <DiscoverPage version={finished} onQueued={refresh} />}
        {section === "Downloads" && <DownloadsPage list={list} refresh={refresh} onToken={() => setSection("General")} />}
        {section === "Hardware" && <HardwarePage />}
        {section === "Storage" && <StoragePage />}
        {section === "General" && <GeneralPage />}
      </main>
    </div>
  );
}
