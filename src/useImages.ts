import { useCallback, useEffect, useState } from "react";
import { api, type ImageItem } from "./api";

export const isWorking = (i: ImageItem) => i.state !== "done" && i.state !== "failed";

/** The history, newest first. It is read twice a second while something is being drawn. */
export function useImages() {
  const [list, setList] = useState<ImageItem[] | null>(null);
  const refresh = useCallback(() => api.images().then(setList, () => {}), []);
  const active = list?.some(isWorking) ?? false;
  useEffect(() => {
    void refresh();
    const timer = setInterval(refresh, active ? 500 : 5000);
    return () => clearInterval(timer);
  }, [active, refresh]);
  return { list: list ?? [], refresh };
}

export type ImagesControl = ReturnType<typeof useImages>;
