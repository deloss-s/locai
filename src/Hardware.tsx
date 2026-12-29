import { RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { api, type Hardware } from "./api";
import { disk, ErrorBox, memory, Page, useLoad } from "./ui";

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="row">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Details({ hw, refresh }: { hw: Hardware; refresh: ReactNode }) {
  const free = hw.memory_bytes - hw.system_reserve_bytes;
  const gpuIsLower = hw.gpu_limit_bytes !== null && hw.gpu_limit_bytes < free;
  const clusters = hw.cpu_clusters.map((c) => `${c.cores} ${c.name}`).join(", ");
  return (
    <>
      <section className="budget">
        <div className="line">
          <h2>Memory for models</h2>
          {refresh}
        </div>
        <p className="figure">
          {memory(hw.budget_bytes)} <span>of {memory(hw.memory_bytes)}</span>
        </p>
        <div className="bar" aria-hidden>
          <i style={{ width: `${(hw.budget_bytes / hw.memory_bytes) * 100}%` }} />
        </div>
        <p className="note">
          {gpuIsLower
            ? "Set by the limit macOS puts on GPU memory."
            : `Total memory minus ${memory(hw.system_reserve_bytes)} kept for macOS.`}
        </p>
      </section>
      <dl>
        <Row label="Chip">{hw.chip ?? "Unknown"}</Row>
        <Row label="CPU cores">
          {hw.cpu_cores ?? "Unknown"} {clusters && <span>({clusters})</span>}
        </Row>
        <Row label="GPU cores">{hw.gpu_cores ?? "Unknown"}</Row>
        <Row label="Memory">{memory(hw.memory_bytes)}</Row>
        <Row label="GPU memory limit">{hw.gpu_limit_bytes ? memory(hw.gpu_limit_bytes) : "Not reported"}</Row>
        <Row label="Free disk space">
          {disk(hw.disk_free_bytes)} <span>of {disk(hw.disk_total_bytes)}</span>
        </Row>
        <Row label="macOS">{hw.macos_version}</Row>
        <Row label="Mac model">{hw.model_identifier ?? "Unknown"}</Row>
      </dl>
    </>
  );
}

export function HardwarePage() {
  const { value: hw, error, busy, reload } = useLoad(api.hardware);
  const refresh = (
    <button className="icon" onClick={reload} disabled={busy} title="Refresh" aria-label="Refresh">
      <RefreshCw size={16} aria-hidden />
    </button>
  );
  return (
    <Page>
      {error && <ErrorBox action="Try again" onAction={reload}>Could not read the hardware. {error}</ErrorBox>}
      {hw ? <Details hw={hw} refresh={refresh} /> : !error && <p className="note">Reading hardware…</p>}
    </Page>
  );
}
