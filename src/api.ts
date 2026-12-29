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

export type Kind = "text" | "image";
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

export interface Model extends Judged {
  id: string;
  source: "locai" | "lmstudio";
  repo: string;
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

export type Warning =
  | { code: "wont_fit"; need_bytes: number; budget_bytes: number }
  | { code: "low_disk"; left_bytes: number };

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly warnings: Warning[] = [],
  ) {
    super(message);
  }
}

export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** `connect` returns the running server, and starts a new one if it has died. */
async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const server = await invoke<{ url: string; token: string }>("connect");
  const response = await fetch(server.url + path, {
    method,
    headers: { Authorization: `Bearer ${server.token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.ok) return response.json();
  const problem = await response.json().catch(() => ({}));
  throw new ApiError(
    problem.code ?? "server",
    problem.message ?? `The local server answered with error ${response.status}`,
    problem.warnings,
  );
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
  deleteToken: () => call<{ saved: boolean }>("DELETE", "/api/token"),
};
