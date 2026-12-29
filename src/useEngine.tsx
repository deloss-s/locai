import { useCallback, useEffect, useState } from "react";
import { api, ApiError, messageOf, type Engine } from "./api";
import { Confirm, memory } from "./ui";

export const DEFAULT_CONTEXT = 8192;
const NONE: Engine = { state: "none", model_id: null, context: null, busy: false, error: null };

/** Asks before running `job` with force when the model is larger than the memory budget. */
export function useMemoryCheck(what = "With this context length it") {
  const [ask, setAsk] = useState<{ error: ApiError; job: () => Promise<void> } | null>(null);
  const run = useCallback(async (job: (force: boolean) => Promise<void>) => {
    try {
      await job(false);
    } catch (e) {
      if (e instanceof ApiError && e.memory) setAsk({ error: e, job: () => job(true) });
      else throw e;
    }
  }, []);
  const dialog = ask && (
    <Confirm title="Not enough memory. Try anyway?" confirm="Try anyway" onClose={() => setAsk(null)} onConfirm={ask.job}>
      <p>
        {what} needs about {memory(ask.error.memory!.need_bytes)} of memory, and models can use{" "}
        {memory(ask.error.memory!.budget_bytes)} on this Mac. The Mac may become slow, or the model may fail to load.
      </p>
    </Confirm>
  );
  return { run, dialog };
}

/** The model in memory. The server is asked every second, because it also unloads idle models by itself. */
export function useEngine() {
  const [engine, setEngine] = useState<Engine>(NONE);
  const [problem, setProblem] = useState<string | null>(null);
  const { run, dialog } = useMemoryCheck();
  const refresh = useCallback(() => {
    // The same state is not a change: otherwise the window would be drawn again every second.
    const show = (next: Engine) => setEngine((old) => (JSON.stringify(old) === JSON.stringify(next) ? old : next));
    return api.engine().then(show, () => show(NONE));
  }, []);
  useEffect(() => {
    void refresh();
    const timer = setInterval(refresh, 1000);
    return () => clearInterval(timer);
  }, [refresh]);
  const guard = async (job: () => Promise<void>) => {
    setProblem(null);
    await job().catch((e) => setProblem(messageOf(e)));
  };
  return {
    engine,
    problem: problem ?? engine.error?.message ?? null,
    dialog,
    load: (id: string, context = DEFAULT_CONTEXT) =>
      guard(() => run(async (force) => setEngine(await api.load(id, context, force)))),
    unload: () => guard(async () => setEngine(await api.unload())),
  };
}

export type EngineControl = ReturnType<typeof useEngine>;
