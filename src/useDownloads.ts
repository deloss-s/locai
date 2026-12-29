import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Download } from "./api";

export const isRunning = (d: Download) => ["queued", "downloading", "verifying"].includes(d.state);

/** The queue, read every second while something is downloading. `finished` grows when a model becomes ready. */
export function useDownloads() {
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
  const active = list.some(isRunning);
  useEffect(() => {
    void refresh();
    const timer = setInterval(refresh, active ? 1000 : 5000);
    return () => clearInterval(timer);
  }, [active, refresh]);
  return { list, finished, refresh };
}
