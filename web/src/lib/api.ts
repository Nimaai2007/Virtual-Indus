import type {
  AskRequest,
  AskResponse,
  BottleneckResponse,
  ExposureComparison,
  IncidentDetailResponse,
  IncidentListResponse,
  InspectionVerdict,
  LineEvent,
  LineStateResponse,
  MetricsResponse,
  RecommendationDecisionRecord,
  RecommendationDecisionRequest,
  StreamMessage,
  UnitVisitRecord,
  WhatIfRequest,
  WhatIfResult,
} from "../types/contracts";

export function resolveApiBase(raw?: string): string {
  const trimmed = raw?.trim();
  if (!trimmed) {
    return "/api";
  }
  return trimmed.replace(/\/+$/, "");
}

const API_BASE = resolveApiBase(import.meta.env.VITE_API_BASE);

export class ApiError extends Error {
  readonly status: number;
  readonly retryAfterSec: number | null;

  constructor(status: number, message: string, retryAfterSec: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSec = retryAfterSec;
  }
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    const text = await resp.text();
    const retryHeader = resp.headers?.get?.("Retry-After");
    const retryAfterSec = retryHeader ? Number.parseInt(retryHeader, 10) : null;
    throw new ApiError(
      resp.status,
      `HTTP ${resp.status}: ${text || resp.statusText}`,
      Number.isFinite(retryAfterSec) ? retryAfterSec : null
    );
  }
  return (await resp.json()) as T;
}

function buildQuery(params: Record<string, string | number | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      sp.set(k, String(v));
    }
  }
  const str = sp.toString();
  return str ? `?${str}` : "";
}

export function fetchHealth(): Promise<{ status: string; events_logged?: number }> {
  return fetchJson<{ status: string; events_logged?: number }>("/health");
}

export function fetchState(asOfTs?: number | null): Promise<LineStateResponse> {
  return fetchJson<LineStateResponse>(`/state${buildQuery({ as_of_ts: asOfTs })}`);
}

export function fetchMetrics(asOfTs?: number | null): Promise<MetricsResponse> {
  return fetchJson<MetricsResponse>(`/metrics${buildQuery({ as_of_ts: asOfTs })}`);
}

export function fetchBottleneck(asOfTs?: number | null): Promise<BottleneckResponse> {
  return fetchJson<BottleneckResponse>(`/bottleneck${buildQuery({ as_of_ts: asOfTs })}`);
}

export function fetchIncidents(): Promise<IncidentListResponse> {
  return fetchJson<IncidentListResponse>("/incidents");
}

export function fetchIncidentDetail(incidentId: string): Promise<IncidentDetailResponse> {
  return fetchJson<IncidentDetailResponse>(`/incidents/${encodeURIComponent(incidentId)}`);
}

export interface EventQueryParams {
  limit?: number;
  machineId?: string | null;
  eventType?: LineEvent["type"] | null;
  startTs?: number | null;
  endTs?: number | null;
}

export function fetchEvents(params: EventQueryParams = {}): Promise<LineEvent[]> {
  return fetchJson<LineEvent[]>(
    `/events${buildQuery({
      limit: params.limit ?? 100,
      machine_id: params.machineId,
      event_type: params.eventType,
      start_ts: params.startTs,
      end_ts: params.endTs,
    })}`
  );
}

export function fetchRecentEvents(limit = 40): Promise<LineEvent[]> {
  return fetchEvents({ limit });
}

export function fetchUnitVisits(unitId?: string | null): Promise<UnitVisitRecord[]> {
  return fetchJson<UnitVisitRecord[]>(`/unit-visits${buildQuery({ unit_id: unitId })}`);
}

export interface UnitTraceItem {
  unit_id: string;
  verdict: InspectionVerdict | null;
  visits: UnitVisitRecord[];
}

export interface TraceUnitsParams {
  unitIds?: string[];
  machineId?: string | null;
  verdict?: InspectionVerdict | null;
  limit?: number;
}

export function fetchTraceUnits(params: TraceUnitsParams = {}): Promise<UnitTraceItem[]> {
  return fetchJson<UnitTraceItem[]>(
    `/trace-units${buildQuery({
      unit_ids: params.unitIds?.length ? params.unitIds.join(",") : null,
      machine_id: params.machineId,
      verdict: params.verdict,
      limit: params.limit ?? 50,
    })}`
  );
}

export interface CompareExposureParams {
  affectedMachineId: string;
  upstreamMachineId?: string | null;
  signal?: string | null;
  asOfTs?: number | null;
}

export function fetchCompareExposure(params: CompareExposureParams): Promise<ExposureComparison[]> {
  return fetchJson<ExposureComparison[]>(
    `/compare-exposure${buildQuery({
      affected_machine_id: params.affectedMachineId,
      upstream_machine_id: params.upstreamMachineId,
      signal: params.signal,
      as_of_ts: params.asOfTs,
    })}`
  );
}

export function postWhatIf(req: WhatIfRequest, asOfTs?: number | null): Promise<WhatIfResult> {
  return fetchJson<WhatIfResult>(`/what-if${buildQuery({ as_of_ts: asOfTs })}`, {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function postAsk(req: AskRequest): Promise<AskResponse> {
  return fetchJson<AskResponse>("/ask", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function postDecision(
  recommendationId: string,
  req: RecommendationDecisionRequest
): Promise<RecommendationDecisionRecord> {
  return fetchJson<RecommendationDecisionRecord>(
    `/recommendations/${encodeURIComponent(recommendationId)}/decision`,
    {
      method: "POST",
      body: JSON.stringify(req),
    }
  );
}

export function streamWebSocketUrl(apiBase: string = API_BASE): string {
  if (apiBase.startsWith("http://") || apiBase.startsWith("https://")) {
    return `${apiBase.replace(/^http/, "ws")}/stream`;
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${apiBase}/stream`;
}

export type { StreamMessage };
