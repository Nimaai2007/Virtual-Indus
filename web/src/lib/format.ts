import type { DataSource, ProvenanceTag } from "../types/contracts";

export function formatPct(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || Number.isNaN(val)) {
    return "—";
  }
  return `${(val * 100).toFixed(digits)}%`;
}

export function formatNum(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || Number.isNaN(val)) {
    return "—";
  }
  return val.toFixed(digits);
}

export function formatMsAsSec(ms: number | null | undefined, digits = 1): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) {
    return "—";
  }
  return `${(ms / 1000).toFixed(digits)}s`;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms) || ms < 0) {
    return "—";
  }
  const totalSec = Math.floor(ms / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

export function formatTime(ts: number | null | undefined): string {
  if (ts === null || ts === undefined || Number.isNaN(ts)) {
    return "—";
  }
  return `${new Date(ts).toISOString().replace("T", " ").slice(0, 19)}Z`;
}

export function formatClock(ts: number | null | undefined): string {
  if (ts === null || ts === undefined || Number.isNaN(ts)) {
    return "—";
  }
  return `${new Date(ts).toISOString().slice(11, 19)}Z`;
}

export function formatDataSource(
  source: DataSource | "mixed" | "unknown" | null | undefined
): string {
  if (source === "simulated") return "Simulated data";
  if (source === "real") return "Real plant data";
  if (source === "mixed") return "Mixed sources";
  return "UNKNOWN";
}

export function formatProvenance(tag: ProvenanceTag | null | undefined): string {
  if (!tag) return "UNKNOWN";
  switch (tag) {
    case "observed":
      return "Observed";
    case "inference":
      return "Inference";
    case "recommendation":
      return "Recommendation";
    case "simulated_outcome":
      return "Simulated outcome";
    case "model_output":
      return "Model output";
    case "assumption":
      return "Assumption";
  }
}

export function formatEventSummary(ev: {
  type: string;
  payload: Record<string, unknown>;
}): string {
  const p = ev.payload;
  switch (ev.type) {
    case "state_change":
      return `${String(p.from ?? "?")} → ${String(p.to ?? "?")} (${String(p.reason_code ?? "")})`;
    case "anomaly":
      return `${String(p.signal ?? "signal")} = ${typeof p.value === "number" ? p.value.toFixed(2) : String(p.value ?? "?")} (base ${typeof p.baseline === "number" ? p.baseline.toFixed(2) : "?"})`;
    case "inspection":
      return `${String(p.unit_id ?? "unit")} · ${String(p.verdict ?? "?").toUpperCase()} (${typeof p.score === "number" ? p.score.toFixed(2) : "?"})`;
    case "cycle_complete":
      return `${String(p.unit_id ?? "unit")} · ${typeof p.cycle_ms === "number" ? `${(p.cycle_ms / 1000).toFixed(2)}s` : "?"}`;
    case "unit_started":
      return `Started ${String(p.unit_id ?? "unit")}`;
    case "data_quality":
      return `${String(p.signal ?? "signal")}: ${String(p.problem ?? "?")}`;
    case "heartbeat":
      return `${String(p.state ?? "?")} · outbox ${String(p.outbox_depth ?? 0)}`;
    default:
      return ev.type;
  }
}

export function sanitizeDecisionNote(raw: string): string {
  return raw.trim();
}
