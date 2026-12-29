import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

/**
 * Keeps a growing list at its end until the user scrolls up. Any move up stops it at once, and it goes on
 * when the user comes back to the end. `reset` changes when the list must jump to the end again.
 */
export function useFollow(reset: string) {
  const box = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const last = useRef(0);
  const [away, setAway] = useState(false);

  const follow = useCallback((on: boolean) => {
    following.current = on;
    setAway(!on);
  }, []);
  const toEnd = useCallback(() => {
    follow(true);
    const e = box.current!;
    e.scrollTop = e.scrollHeight;
    last.current = e.scrollTop; // so that this move is not taken for the user's
  }, [follow]);
  useLayoutEffect(toEnd, [reset, toEnd]);

  useEffect(() => {
    const e = box.current!;
    const grown = new ResizeObserver(() => {
      if (!following.current) return;
      e.scrollTop = e.scrollHeight;
      last.current = e.scrollTop;
    });
    grown.observe(inner.current!);
    grown.observe(e);
    const wheel = (w: WheelEvent) => {
      if (w.deltaY < 0 && e.scrollTop > 0) follow(false);
    };
    const scroll = () => {
      const top = e.scrollTop;
      const left = e.scrollHeight - top - e.clientHeight;
      if (top < last.current && left > 8) follow(false);
      else if (top > last.current && left < 24) follow(true);
      last.current = top;
    };
    e.addEventListener("wheel", wheel, { passive: true });
    e.addEventListener("scroll", scroll, { passive: true });
    return () => {
      grown.disconnect();
      e.removeEventListener("wheel", wheel);
      e.removeEventListener("scroll", scroll);
    };
  }, [follow]);
  return { box, inner, away, toEnd };
}
