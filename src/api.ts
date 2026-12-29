import { invoke } from "@tauri-apps/api/core";

export interface Hardware {
  chip: string | null;
  model_identifier: string | null;
  cpu_cores: number | null;
  cpu_clusters: { name: string; cores: number }[];
  gpu_cores: number | null;
  macos_version: string;
  memory_bytes: number;
  gpu_limit_bytes: number | null;
  system_reserve_bytes: number;
  budget_bytes: number;
  disk_total_bytes: number;
  disk_free_bytes: number;
  models_dir: string;
}

export type Kind = "text" | "image" | "lora";
export type Label = "Recommended" | "Fits" | "Tight" | "Won’t fit" | "Unsupported";

export interface Judged {
  file: string | null;
  kind: Kind;
  format: string;
  quant: string;
  size_bytes: number;
  need_bytes: number | null;
  measured: boolean;
  context_length: number | null;
  label: Label;
  reason: string | null;
}

export interface ImageOptions {
  /** The number of steps the model is made for, or null when it cannot be changed. */
  steps: number | null;
  guidance: boolean;
  default_guidance: number | null;
  negative: boolean;
  lora: boolean;
  /** A LoRA suits models of its own family. */
  family: string;
}

export interface Model extends Judged {
  id: string;
  source: "locai" | "lmstudio";
  repo: string;
  /** Image models and LoRAs whose model is known. */
  options: ImageOptions | null;
  /** What a LoRA from the catalog was trained for. */
  settings: { steps: number; guidance: number } | null;
}

export interface ImageLora {
  id: string;
  name: string;
  strength: number;
}

export interface ImageSettings {
  model_id: string | null;
  prompt: string;
  negative_prompt: string;
  width: number;
  height: number;
  steps: number | null;
  guidance: number | null;
  seed: number | null;
  loras: ImageLora[];
}

export interface ImageItem extends ImageSettings {
  id: string;
  created: number;
  state: "queued" | "loading" | "reading" | "drawing" | "finishing" | "done" | "failed";
  model: string;
  step: number;
  total: number | null;
  seconds_left: number | null;
  seconds: number | null;
  file: string | null;
  error: { code: string; message: string } | null;
}

export interface Offer extends Judged {
  repo: string;
  installed: boolean;
  download_state: DownloadState | null;
}

export interface Entry {
  title: string;
  author: string | null;
  kind: Kind;
  note: string | null;
  license: string | null;
  gated: boolean;
  reason: string | null;
  suggested: number | null;
  variants: Offer[];
}

export type DownloadState = "queued" | "downloading" | "verifying" | "paused" | "failed" | "completed";

export interface Download {
  id: string;
  state: DownloadState;
  error: { code: string; message: string } | null;
  repo: string;
  file: string | null;
  kind: Kind;
  format: string;
  quant: string;
  total: number;
  done: number;
  speed: number;
  seconds_left: number | null;
  waiting_for_network: boolean;
}

export interface Storage {
  models_dir: string;
  models_bytes: number;
  incomplete_bytes: number;
  disk_free_bytes: number;
  disk_total_bytes: number;
  lmstudio_dir: string;
  lmstudio_exists: boolean;
  lmstudio_connected: boolean;
}

export interface Engine {
  state: "none" | "loading" | "ready";
  model_id: string | null;
  context: number | null;
  busy: boolean;
  error: { code: string; message: string; model_id: string } | null;
}

export interface ChatSettings {
  system_prompt: string;
  temperature: number;
  top_p: number;
  max_tokens: number | null;
  context_length: number;
}

export type MessageState = "queued" | "loading" | "reading" | "writing" | "done" | "stopped" | "failed";

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  thinking: string;
  state: MessageState;
  model: string | null;
  progress?: number;
  tokens: number | null;
  speed: number | null;
  end: "stop" | "length" | "context" | null;
  error: { code: string; message: string } | null;
}

export interface Chat {
  id: string;
  title: string;
  model_id: string | null;
  settings: ChatSettings;
  messages: Message[];
}

export interface ChatItem {
  id: string;
  title: string;
  updated: number;
  active: boolean;
  pinned: boolean;
}

export type Warning =
  | { code: "wont_fit"; need_bytes: number; budget_bytes: number }
  | { code: "low_disk"; left_bytes: number };

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly warnings: Warning[] = [],
    readonly memory: { need_bytes: number; budget_bytes: number } | null = null,
  ) {
    super(message);
  }
}

export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** `connect` returns the running server, and starts a new one if it has died. */
async function send(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  const server = await invoke<{ url: string; token: string }>("connect");
  const response = await fetch(server.url + path, {
    method,
    headers: { Authorization: `Bearer ${server.token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal,
  });
  if (response.ok) return response;
  const problem = await response.json().catch(() => ({}));
  throw new ApiError(
    problem.code ?? "server",
    problem.message ?? `The local server answered with error ${response.status}`,
    problem.warnings,
    problem.code === "wont_fit" ? problem : null,
  );
}

const call = async <T>(method: string, path: string, body?: unknown): Promise<T> =>
  (await send(method, path, body)).json();

/** Calls `onLine` for every JSON line until the answer is finished. */
async function readLines<T>(path: string, signal: AbortSignal, onLine: (line: T) => void) {
  const reader = (await send("GET", path, undefined, signal)).body!.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    const lines = (rest + decoder.decode(value, { stream: true })).split("\n");
    rest = lines.pop()!;
    for (const line of lines) onLine(JSON.parse(line));
  }
}

const query = (values: Record<string, string>) => `?${new URLSearchParams(values)}`;

export const api = {
  hardware: () => call<Hardware>("GET", "/api/hardware"),
  engines: () => call<Record<string, string>>("GET", "/api/engines"),
  models: () => call<Model[]>("GET", "/api/models"),
  deletion: (id: string) => call<{ freed_bytes: number }>("GET", `/api/models/deletion${query({ id })}`),
  deleteModel: (id: string) => call("DELETE", `/api/models${query({ id })}`),
  discover: () => call<Entry[]>("GET", "/api/discover"),
  search: (q: string, kind: Kind) => call<Entry[]>("GET", `/api/search${query({ q, kind })}`),
  downloads: () => call<Download[]>("GET", "/api/downloads"),
  download: (repo: string, file: string | null, confirmed: string[]) =>
    call<Download>("POST", "/api/downloads", { repo, file, confirmed }),
  pause: (id: string) => call("POST", `/api/downloads/${id}/pause`),
  resume: (id: string) => call("POST", `/api/downloads/${id}/resume`),
  removeDownload: (id: string) => call("DELETE", `/api/downloads/${id}`),
  storage: () => call<Storage>("GET", "/api/storage"),
  changeStorage: (change: Partial<Pick<Storage, "models_dir" | "lmstudio_dir" | "lmstudio_connected">>) =>
    call<Storage>("PUT", "/api/storage", change),
  clean: () => call<Storage>("POST", "/api/storage/clean"),
  token: () => call<{ saved: boolean }>("GET", "/api/token"),
  saveToken: (token: string) => call<{ saved: boolean }>("PUT", "/api/token", { token }),
  engine: () => call<Engine>("GET", "/api/engine"),
  load: (model_id: string, context_length: number, force: boolean) =>
    call<Engine>("POST", "/api/engine/load", { model_id, context_length, force }),
  unload: () => call<Engine>("POST", "/api/engine/unload"),
  chats: (q: string) => call<ChatItem[]>("GET", `/api/chats${query({ q })}`),
  chat: (id: string) => call<Chat>("GET", `/api/chats/${id}`),
  createChat: (model_id: string | null, settings: ChatSettings) =>
    call<Chat>("POST", "/api/chats", { model_id, settings }),
  changeChat: (id: string, change: { title?: string; pinned?: boolean; model_id?: string; settings?: Partial<ChatSettings> }) =>
    call<Chat>("PUT", `/api/chats/${id}`, change),
  deleteChat: (id: string) => call("DELETE", `/api/chats/${id}`),
  answer: (id: string, ask: { text?: string; replace?: string; force?: boolean }) =>
    call<Chat>("POST", `/api/chats/${id}/answer`, ask),
  stop: (id: string) => call<Chat>("POST", `/api/chats/${id}/stop`),
  live: (id: string, signal: AbortSignal, onLine: (line: Message) => void) =>
    readLines<Message>(`/api/chats/${id}/live`, signal, onLine),
  images: () => call<ImageItem[]>("GET", "/api/images"),
  makeImages: (ask: ImageSettings & { count: number; force: boolean }) => call<ImageItem[]>("POST", "/api/images", ask),
  removeImage: (id: string) => call("DELETE", `/api/images/${id}`),
  picture: async (id: string, size: "file" | "small", signal: AbortSignal) =>
    (await send("GET", `/api/images/${id}/${size}`, undefined, signal)).blob(),
  saveImage: (id: string, path: string) => call("POST", `/api/images/${id}/save`, { path }),
  copyImage: (id: string) => call("POST", `/api/images/${id}/copy`),
  addLora: (path: string) => call<{ id: string }>("POST", "/api/loras", { path }),
  preferences: () => call<{ idle_minutes: number }>("GET", "/api/preferences"),
  changePreferences: (idle_minutes: number) =>
    call<{ idle_minutes: number }>("PUT", "/api/preferences", { idle_minutes }),
  deleteToken: () => call<{ saved: boolean }>("DELETE", "/api/token"),
};
