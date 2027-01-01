import type {
  AskRequest,
  AskResponse,
  BottleneckResponse,
  IncidentListResponse,
  LineEvent,
  LineStateResponse,
  MetricsResponse,
  RecommendationDecisionRecord,
  RecommendationDecisionRequest,
  StreamMessage,
} from "./types/contracts";

export function resolveApiBase(raw?: string): string {
  const trimmed = raw?.trim();
  if (!trimmed) {
    return "/api";
  }
  return trimmed.replace(/\/+$/, "");
}

const API_BASE = resolveApiBase(import.meta.env.VITE_API_BASE);

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${text || resp.statusText}`);
  }
  return (await resp.json()) as T;
}

export function fetchHealth(): Promise<{ status: string }> {
  return fetchJson<{ status: string }>("/health");
}

export function fetchState(): Promise<LineStateResponse> {
  return fetchJson<LineStateResponse>("/state");
}

export function fetchMetrics(): Promise<MetricsResponse> {
  return fetchJson<MetricsResponse>("/metrics");
}

export function fetchBottleneck(): Promise<BottleneckResponse> {
  return fetchJson<BottleneckResponse>("/bottleneck");
}

export function fetchIncidents(): Promise<IncidentListResponse> {
  return fetchJson<IncidentListResponse>("/incidents");
}

export function fetchRecentEvents(limit = 40): Promise<LineEvent[]> {
  return fetchJson<LineEvent[]>(`/events?limit=${limit}`);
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
