import { FormEvent, useEffect, useMemo, useState } from "react";
import {
  fetchBottleneck,
  fetchHealth,
  fetchIncidents,
  fetchMetrics,
  fetchRecentEvents,
  fetchState,
  postAsk,
  postDecision,
  streamWebSocketUrl,
} from "./api";
import type {
  AskResponse,
  BottleneckResponse,
  DecisionAction,
  IncidentRecord,
  LineEvent,
  LineStateResponse,
  LossBreakdown,
  MachineMetrics,
  MetricsResponse,
  StreamMessage,
  WindowMetrics,
} from "./types/contracts";

function formatPct(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) {
    return "—";
  }
  return `${(val * 100).toFixed(1)}%`;
}

function formatNum(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || Number.isNaN(val)) {
    return "—";
  }
  return val.toFixed(digits);
}

function formatMsAsSec(ms: number | undefined): string {
  if (ms === undefined) {
    return "0.0s";
  }
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatTime(ts: number | null | undefined): string {
  if (ts === null || ts === undefined) {
    return "—";
  }
  return new Date(ts).toISOString().replace("T", " ").slice(0, 19) + "Z";
}

function lossSegments(losses: LossBreakdown, totalMs: number): Array<{ cls: string; pct: number; label: string }> {
  if (totalMs <= 0) {
    return [];
  }
  const items: Array<{ cls: string; ms: number; label: string }> = [
    { cls: "loss-producing", ms: losses.producing_ms ?? 0, label: "Producing" },
    { cls: "loss-down", ms: losses.down_ms ?? 0, label: "Down" },
    { cls: "loss-blocked", ms: losses.blocked_ms ?? 0, label: "Blocked" },
    { cls: "loss-starved", ms: losses.starved_ms ?? 0, label: "Starved" },
    { cls: "loss-setup", ms: losses.setup_ms ?? 0, label: "Setup" },
    { cls: "loss-unknown", ms: losses.unknown_ms ?? 0, label: "Unknown" },
  ];
  return items
    .filter((i) => i.ms > 0)
    .map((i) => ({
      cls: i.cls,
      pct: Math.max(1, (i.ms / totalMs) * 100),
      label: `${i.label}: ${formatMsAsSec(i.ms)}`,
    }));
}

const INITIAL_RETRY_DELAYS_MS = [2000, 4000, 8000, 15000, 15000, 15000, 15000, 15000];
const HEALTH_KEEPALIVE_INTERVAL_MS = 5 * 60 * 1000;

export default function App() {
  const [lineState, setLineState] = useState<LineStateResponse | null>(null);
  const [metrics, setMetrics] = useState<MetricsResponse | null>(null);
  const [bottleneck, setBottleneck] = useState<BottleneckResponse | null>(null);
  const [incidents, setIncidents] = useState<IncidentRecord[]>([]);
  const [events, setEvents] = useState<LineEvent[]>([]);
  const [wakingUp, setWakingUp] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<"connecting" | "connected" | "disconnected">("connecting");
  const [windowTab, setWindowTab] = useState<"rolling_5m" | "shift">("rolling_5m");

  const [question, setQuestion] = useState("");
  const [askLoading, setAskLoading] = useState(false);
  const [askResult, setAskResult] = useState<AskResponse | null>(null);
  const [askError, setAskError] = useState<string | null>(null);

  const [decisionNotes, setDecisionNotes] = useState<Record<string, string>>({});
  const [decisionError, setDecisionError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let initialLoaded = false;
    let initialRetryTimer: number | undefined;

    async function loadInitial(attempt = 0) {
      if (!active) return;
      try {
        const [st, met, bn, inc, evs] = await Promise.all([
          fetchState(),
          fetchMetrics(),
          fetchBottleneck(),
          fetchIncidents(),
          fetchRecentEvents(30),
        ]);
        if (!active) return;
        initialLoaded = true;
        setLineState(st);
        setMetrics(met);
        setBottleneck(bn);
        setIncidents(inc.incidents ?? []);
        setEvents(evs);
        setWakingUp(false);
        setApiError(null);
      } catch (err) {
        if (!active || initialLoaded) return;
        if (attempt < INITIAL_RETRY_DELAYS_MS.length) {
          setWakingUp(true);
          setApiError(null);
          const delay = INITIAL_RETRY_DELAYS_MS[attempt];
          initialRetryTimer = window.setTimeout(() => {
            void loadInitial(attempt + 1);
          }, delay);
        } else {
          setWakingUp(false);
          setApiError(err instanceof Error ? err.message : String(err));
        }
      }
    }

    void loadInitial();

    const healthTimer = window.setInterval(() => {
      if (!active) return;
      void fetchHealth().catch(() => {
        // Keepalive ping failure is non-fatal while tab stays open.
      });
    }, HEALTH_KEEPALIVE_INTERVAL_MS);

    let ws: WebSocket | null = null;
    let reconnectTimer: number | undefined;

    function connectWs() {
      if (!active) return;
      setWsStatus("connecting");
      try {
        ws = new WebSocket(streamWebSocketUrl());
      } catch {
        setWsStatus("disconnected");
        return;
      }

      ws.onopen = () => {
        if (active) {
          setWsStatus("connected");
          setWakingUp(false);
          setApiError(null);
        }
      };

      ws.onmessage = (evt) => {
        if (!active) return;
        try {
          const msg = JSON.parse(String(evt.data)) as StreamMessage;
          if (msg.type === "state") {
            initialLoaded = true;
            setWakingUp(false);
            setLineState(msg.data as unknown as LineStateResponse);
          } else if (msg.type === "metrics") {
            setMetrics(msg.data as unknown as MetricsResponse);
          } else if (msg.type === "bottleneck") {
            setBottleneck(msg.data as unknown as BottleneckResponse);
          } else if (msg.type === "incident") {
            const updated = msg.data as unknown as IncidentRecord;
            setIncidents((prev) => {
              const idx = prev.findIndex((i) => i.incident_id === updated.incident_id);
              if (idx >= 0) {
                const copy = [...prev];
                copy[idx] = updated;
                return copy;
              }
              return [updated, ...prev];
            });
          } else if (msg.type === "event") {
            const ev = msg.data as unknown as LineEvent;
            setEvents((prev) => [...prev.slice(-29), ev]);
          }
        } catch {
          // Ignore malformed frame safely.
        }
      };

      ws.onclose = () => {
        if (!active) return;
        setWsStatus("disconnected");
        reconnectTimer = window.setTimeout(connectWs, 1500);
      };
    }

    connectWs();

    return () => {
      active = false;
      if (initialRetryTimer !== undefined) {
        window.clearTimeout(initialRetryTimer);
      }
      window.clearInterval(healthTimer);
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
      }
      if (ws) {
        ws.close();
      }
    };
  }, []);

  const activeWindow: WindowMetrics | null = useMemo(() => {
    if (!metrics) return null;
    return windowTab === "rolling_5m" ? metrics.rolling_5m : metrics.shift;
  }, [metrics, windowTab]);

  const staleMachines = useMemo(() => {
    if (!lineState) return [];
    return lineState.machines.filter(
      (m) => m.stale || m.state === "UNKNOWN" || (m.data_quality_issues?.length ?? 0) > 0
    );
  }, [lineState]);

  const bufferByUpstream = useMemo(() => {
    const map = new Map<string, LineStateResponse["buffers"][number]>();
    for (const b of lineState?.buffers ?? []) {
      map.set(b.upstream_machine_id, b);
    }
    return map;
  }, [lineState]);

  async function handleAskSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) return;
    setAskLoading(true);
    setAskError(null);
    try {
      const resp = await postAsk({ question: trimmed });
      setAskResult(resp);
    } catch (err) {
      setAskError(err instanceof Error ? err.message : String(err));
    } finally {
      setAskLoading(false);
    }
  }

  async function handleDecision(recommendationId: string, decision: DecisionAction) {
    setDecisionError(null);
    try {
      const note = decisionNotes[recommendationId] ?? "";
      const record = await postDecision(recommendationId, {
        decision,
        note,
        decided_by: "operator",
      });
      setIncidents((prev) =>
        prev.map((inc) =>
          inc.incident_id !== record.incident_id
            ? inc
            : {
                ...inc,
                recommendations: (inc.recommendations ?? []).map((rec) =>
                  rec.recommendation_id === recommendationId
                    ? { ...rec, latest_decision: record }
                    : rec
                ),
              }
        )
      );
    } catch (err) {
      setDecisionError(err instanceof Error ? err.message : String(err));
    }
  }

  const agreementLabel = useMemo(() => {
    if (!bottleneck) return "—";
    if (bottleneck.agreement === true) return "Methods Agree";
    if (bottleneck.agreement === false) return "Methods Disagree";
    return "No Agreement / Partial Verdict";
  }, [bottleneck]);

  return (
    <div className="app-shell">
      <header className="top-bar">
        <div>
          <h1>Serial Line Digital Twin</h1>
          <div className="meta-row">
            <span>Line: {lineState?.line_id ?? "—"}</span>
            <span>Source: {lineState?.data_source ?? "—"}</span>
            <span>As of: {formatTime(lineState?.as_of_ts)}</span>
            <span>Events applied: {lineState?.total_events_applied ?? "—"}</span>
          </div>
        </div>
        <div className="meta-row">
          <span className={`pill ${wsStatus === "connected" ? "pill-live" : "pill-stale"}`}>
            Stream: {wsStatus.toUpperCase()}
          </span>
          {staleMachines.length > 0 && (
            <span className="pill pill-stale">
              {staleMachines.length} Stale / Unknown
            </span>
          )}
        </div>
      </header>

      {wakingUp && (
        <div className="alert-banner info-banner" role="status">
          Waking up the server…
        </div>
      )}

      {apiError && (
        <div className="alert-banner" role="alert">
          API unreachable: {apiError}
        </div>
      )}

      {wsStatus === "disconnected" && !wakingUp && (
        <div className="alert-banner" role="alert">
          Live WebSocket stream disconnected — displayed values may be stale until reconnected.
        </div>
      )}

      {staleMachines.length > 0 && (
        <div className="alert-banner" role="alert">
          <strong>Missing / Stale Telemetry Warning:</strong>{" "}
          {staleMachines
            .map(
              (m) =>
                `${m.machine_id} (${m.state}${m.stale_reason ? `: ${m.stale_reason}` : ""}${
                  m.data_quality_issues && m.data_quality_issues.length > 0
                    ? ` [${m.data_quality_issues.join(", ")}]`
                    : ""
                })`
            )
            .join(" · ")}
        </div>
      )}

      {(lineState?.clock_skew_alerts?.length ?? 0) > 0 && (
        <div className="alert-banner" role="alert">
          <strong>Clock Skew Flagged (&gt;500 ms):</strong>{" "}
          {lineState?.clock_skew_alerts
            ?.slice(-3)
            .map((a) => `${a.machine_id}: ${a.skew_ms} ms (${a.event_id})`)
            .join(" · ")}
        </div>
      )}

      <section className="bottleneck-banner" aria-label="Bottleneck Detection">
        <div className="bottleneck-box">
          <h3>Reported Bottleneck</h3>
          <div className="bottleneck-value">
            {bottleneck
              ? bottleneck.status === "no_verdict" || !bottleneck.reported_bottleneck_machine_id
                ? "NO VERDICT"
                : bottleneck.reported_bottleneck_machine_id
              : "—"}
          </div>
          <div className="muted">
            {bottleneck?.pending_candidate_machine_id
              ? `Pending shift → ${bottleneck.pending_candidate_machine_id} (${Math.round(
                  (bottleneck.persistence_ms ?? 30000) / 1000
                )}s hysteresis)`
              : "30s persistence rule"}
          </div>
        </div>
        <div className="bottleneck-box">
          <h3>Method Agreement</h3>
          <div className="bottleneck-value">{agreementLabel}</div>
          <div className="muted">
            Window: {bottleneck ? formatMsAsSec(bottleneck.window_ms) : "—"}
          </div>
        </div>
        <div className="bottleneck-box">
          <h3>Method A (Active Period)</h3>
          <div className="bottleneck-value">
            {bottleneck
              ? bottleneck.method_a.status === "no_verdict"
                ? `NO VERDICT (${bottleneck.method_a.reason ?? "unknown"})`
                : bottleneck.method_a.bottleneck_machine_id ?? "NO VERDICT"
              : "—"}
          </div>
          <div className="muted">
            {bottleneck?.method_a.shift_count !== undefined
              ? `Momentary shifts: ${bottleneck.method_a.shift_count}`
              : ""}
          </div>
        </div>
        <div className="bottleneck-box">
          <h3>Method B (Arrows)</h3>
          <div className="bottleneck-value">
            {bottleneck
              ? bottleneck.method_b.status === "no_verdict"
                ? `NO VERDICT (${bottleneck.method_b.reason ?? "none"})`
                : bottleneck.method_b.bottleneck_machine_id ?? "NO VERDICT"
              : "—"}
          </div>
          <div className="muted">
            {(bottleneck?.method_b.arrows?.length ?? 0) > 0
              ? bottleneck?.method_b.arrows
                  ?.map((a) => `${a.from_machine_id}→${a.to_machine_id}`)
                  .join(" ")
              : ""}
          </div>
        </div>
      </section>

      <section aria-label="Production Line Machines and Buffers">
        {!lineState ? (
          <div className="panel muted">Waiting for twin core API `/state` response...</div>
        ) : (
          <div className="line-strip">
            {lineState.machines.map((machine) => {
              const buf = bufferByUpstream.get(machine.machine_id);
              const isStale = machine.stale || machine.state === "UNKNOWN";
              return (
                <div
                  key={machine.machine_id}
                  style={{ display: "contents" }}
                >
                  <article
                    className={`machine-card state-${machine.state} ${isStale ? "is-stale" : ""}`}
                    data-testid={`machine-card-${machine.machine_id}`}
                  >
                    <div className="machine-header">
                      <span className="machine-id">{machine.machine_id}</span>
                      <span className={`state-badge badge-${machine.state}`}>
                        {machine.state}
                      </span>
                    </div>
                    <div className="kv-line">
                      <span>Unit</span>
                      <strong className="mono">{machine.current_unit_id ?? "—"}</strong>
                    </div>
                    <div className="kv-line">
                      <span>Outbox</span>
                      <strong>{machine.outbox_depth ?? "—"}</strong>
                    </div>
                    <div className="kv-line">
                      <span>Since</span>
                      <span>{formatTime(machine.state_since_ts)}</span>
                    </div>
                    {isStale && (
                      <div className="muted">
                        Stale: {machine.stale_reason ?? "UNKNOWN"}
                      </div>
                    )}
                    {(machine.data_quality_issues?.length ?? 0) > 0 && (
                      <div className="muted">
                        DQ: {machine.data_quality_issues?.join(", ")}
                      </div>
                    )}
                    {machine.clock_skew_flagged && (
                      <div className="muted">
                        Clock skew: {machine.clock_skew_ms} ms
                      </div>
                    )}
                  </article>
                  {buf && (
                    <div
                      key={buf.buffer_id}
                      className={`buffer-connector ${buf.level >= buf.capacity ? "is-full" : ""}`}
                      data-testid={`buffer-card-${buf.buffer_id}`}
                    >
                      <strong>{buf.buffer_id}</strong>
                      <div className="buffer-bar-track">
                        <div
                          className="buffer-bar-fill"
                          style={{ width: `${Math.min(100, buf.fill_ratio * 100)}%` }}
                        />
                      </div>
                      <span className="mono">
                        {buf.level}/{buf.capacity}
                      </span>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      <div className="panel-grid">
        <section className="panel" aria-label="OEE and Loss Breakdown">
          <div className="panel-title-row">
            <div>
              <h2>OEE &amp; Loss Breakdown</h2>
              <div className="muted">
                Line throughput:{" "}
                <strong>
                  {activeWindow
                    ? activeWindow.line_throughput_per_hour !== null &&
                      activeWindow.line_throughput_per_hour !== undefined
                      ? `${formatNum(activeWindow.line_throughput_per_hour, 1)} good units/hr (${activeWindow.good_units_out} units)`
                      : "—"
                    : "—"}
                </strong>
              </div>
            </div>
            <div className="tab-group">
              <button
                type="button"
                className={`tab-btn ${windowTab === "rolling_5m" ? "active" : ""}`}
                onClick={() => setWindowTab("rolling_5m")}
              >
                Rolling 5m
              </button>
              <button
                type="button"
                className={`tab-btn ${windowTab === "shift" ? "active" : ""}`}
                onClick={() => setWindowTab("shift")}
              >
                Shift
              </button>
            </div>
          </div>

          {!activeWindow ? (
            <div className="muted">Waiting for `/metrics` response from API...</div>
          ) : (
            <table className="oee-table">
              <thead>
                <tr>
                  <th>Machine</th>
                  <th>OEE</th>
                  <th>A</th>
                  <th>P</th>
                  <th>Q</th>
                  <th>Counts (Good/Tot)</th>
                  <th>Loss Breakdown</th>
                </tr>
              </thead>
              <tbody>
                {activeWindow.machines.map((mm: MachineMetrics) => {
                  const totalLossSpan = Math.max(1, mm.planned_time_ms);
                  const segs = lossSegments(mm.losses, totalLossSpan);
                  return (
                    <tr key={mm.machine_id}>
                      <td>
                        <strong>{mm.machine_id}</strong>
                        {mm.unknown_data_present && <div className="muted">UNKNOWN</div>}
                      </td>
                      <td>{formatPct(mm.oee)}</td>
                      <td>{formatPct(mm.availability)}</td>
                      <td>{formatPct(mm.performance)}</td>
                      <td>{formatPct(mm.quality)}</td>
                      <td className="mono">
                        {mm.good_count}/{mm.total_count}
                      </td>
                      <td>
                        <div className="loss-strip" title={segs.map((s) => s.label).join(" | ")}>
                          {segs.map((s) => (
                            <div
                              key={s.cls}
                              className={s.cls}
                              style={{ width: `${s.pct}%` }}
                            />
                          ))}
                        </div>
                        <div className="muted">
                          P:{formatMsAsSec(mm.losses.producing_ms)} · D:{formatMsAsSec(mm.losses.down_ms)} · S:{formatMsAsSec(mm.losses.starved_ms)} · B:{formatMsAsSec(mm.losses.blocked_ms)} · U:{formatMsAsSec(mm.losses.unknown_ms)}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </section>

        <section className="panel" aria-label="Incidents and Operator Ask">
          <h2>Incidents &amp; Advisory Decisions</h2>
          <div className="muted">Decisions are recorded in the twin core only — nothing actuates a machine.</div>
          {decisionError && <div className="alert-banner">{decisionError}</div>}

          {incidents.length === 0 ? (
            <div className="muted">No incidents reported by API.</div>
          ) : (
            incidents.map((inc) => (
              <div key={inc.incident_id} className="incident-card">
                <div className="machine-header">
                  <strong>{inc.title}</strong>
                  <span className="pill">{inc.trigger}</span>
                </div>
                <div className="muted">{inc.summary}</div>
                <div className="muted mono">
                  Evidence ({inc.evidence_event_ids?.length ?? 0}):{" "}
                  {(inc.evidence_event_ids ?? []).slice(0, 6).join(", ") || "—"}
                </div>
                {(inc.exposure_comparisons ?? []).map((exp, idx) => (
                  <div key={idx} className="muted">
                    Association ({exp.upstream_machine_id} {exp.anomaly_signal}):{" "}
                    {exp.association_summary}
                    {exp.insufficient_evidence ? " [insufficient evidence]" : ""}
                  </div>
                ))}
                {(inc.recommendations ?? []).map((rec) => (
                  <div key={rec.recommendation_id} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    <div>
                      <strong>[{rec.priority.toUpperCase()}]</strong> {rec.action}
                      {rec.what_if_effect ? ` (${rec.what_if_effect})` : ""}
                    </div>
                    {rec.latest_decision ? (
                      <div className="muted">
                        Recorded: <strong>{rec.latest_decision.decision.toUpperCase()}</strong>{" "}
                        {rec.latest_decision.note ? `— "${rec.latest_decision.note}"` : ""} (
                        {formatTime(rec.latest_decision.decided_at_ts)})
                      </div>
                    ) : (
                      <>
                        <input
                          type="text"
                          className="text-input"
                          placeholder="Operator note (optional)"
                          value={decisionNotes[rec.recommendation_id] ?? ""}
                          onChange={(e) =>
                            setDecisionNotes((prev) => ({
                              ...prev,
                              [rec.recommendation_id]: e.target.value,
                            }))
                          }
                        />
                        <div className="btn-row">
                          <button
                            type="button"
                            className="action-btn approve"
                            onClick={() => void handleDecision(rec.recommendation_id, "approve")}
                          >
                            Approve
                          </button>
                          <button
                            type="button"
                            className="action-btn reject"
                            onClick={() => void handleDecision(rec.recommendation_id, "reject")}
                          >
                            Reject
                          </button>
                          <button
                            type="button"
                            className="action-btn defer"
                            onClick={() => void handleDecision(rec.recommendation_id, "defer")}
                          >
                            Defer
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                ))}
              </div>
            ))
          )}

          <h2>Ask the Twin Reasoner</h2>
          <form onSubmit={(e) => void handleAskSubmit(e)} style={{ display: "flex", gap: 8 }}>
            <input
              type="text"
              className="text-input"
              placeholder="Ask a question about line state, bottleneck, or incidents..."
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
            />
            <button type="submit" className="action-btn primary" disabled={askLoading}>
              {askLoading ? "Asking..." : "Ask"}
            </button>
          </form>
          {askError && <div className="alert-banner">{askError}</div>}
          {askResult && (
            <div className="incident-card">
              <div className="machine-header">
                <strong>Reasoner ({askResult.status})</strong>
                {askResult.answer && <span className="pill">{askResult.answer.confidence}</span>}
              </div>
              {askResult.answer ? (
                <>
                  <div>{askResult.answer.headline}</div>
                  {askResult.answer.suspected_root_cause && (
                    <div className="muted">Association: {askResult.answer.suspected_root_cause}</div>
                  )}
                  <div className="mono muted">
                    Evidence: {(askResult.answer.evidence ?? []).join(", ") || "—"}
                  </div>
                </>
              ) : (
                <div className="muted">{askResult.template_summary ?? "No response."}</div>
              )}
            </div>
          )}

          <h2>Live Event Stream</h2>
          <div className="event-feed">
            {events.length === 0 ? (
              <div className="muted">No events received yet.</div>
            ) : (
              [...events]
                .reverse()
                .slice(0, 15)
                .map((ev) => (
                  <div key={ev.event_id} className="event-row">
                    <span className="mono">{ev.event_id}</span>
                    <span>{ev.type}</span>
                    <span className="muted">{formatTime(ev.ts)}</span>
                  </div>
                ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
