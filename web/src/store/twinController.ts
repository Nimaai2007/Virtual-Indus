import {
  fetchBottleneck,
  fetchHealth,
  fetchIncidents,
  fetchMetrics,
  fetchRecentEvents,
  fetchState,
  streamWebSocketUrl,
} from "../lib/api";
import {
  HEALTH_KEEPALIVE_INTERVAL_MS,
  INITIAL_RETRY_DELAYS_MS,
  WS_RECONNECT_DELAY_MS,
} from "../lib/constants";
import type {
  BottleneckResponse,
  IncidentRecord,
  LineEvent,
  LineStateResponse,
  MetricsResponse,
  StreamMessage,
} from "../types/contracts";
import { useTwinStore } from "./useTwinStore";

/**
 * Starts the single twin-core lifecycle:
 * - Parallel initial fetch with cold-start retry ("Waking up the server…")
 * - 5-minute /health keepalive ping
 * - Single WebSocket /stream with automatic reconnect
 * - Heartbeat packet batching timer (1.5s) to keep 3D cables calm
 */
export function startTwinController(): () => void {
  let active = true;
  let initialLoaded = false;
  let initialRetryTimer: number | undefined;
  let reconnectTimer: number | undefined;
  let ws: WebSocket | null = null;

  const store = useTwinStore.getState;

  async function loadInitial(attempt = 0) {
    if (!active) return;
    try {
      const [st, met, bn, inc, evs] = await Promise.all([
        fetchState(),
        fetchMetrics(),
        fetchBottleneck(),
        fetchIncidents(),
        fetchRecentEvents(100),
      ]);
      if (!active) return;
      initialLoaded = true;
      const s = store();
      s.setLineState(st);
      s.setMetrics(met);
      s.setBottleneck(bn);
      s.setIncidents(inc.incidents ?? []);
      s.setInitialEvents(evs);
      s.setWakingUp(false);
      s.setApiError(null);
    } catch (err) {
      if (!active || initialLoaded) return;
      if (attempt < INITIAL_RETRY_DELAYS_MS.length) {
        store().setWakingUp(true);
        store().setApiError(null);
        const delay = INITIAL_RETRY_DELAYS_MS[attempt];
        initialRetryTimer = window.setTimeout(() => {
          void loadInitial(attempt + 1);
        }, delay);
      } else {
        store().setWakingUp(false);
        store().setApiError(err instanceof Error ? err.message : String(err));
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

  const hbBatchTimer = window.setInterval(() => {
    if (!active) return;
    const now = Date.now();
    const s = store();
    s.flushHeartbeatBatch(now);
    s.prunePackets(now);
  }, 1500);

  function connectWs() {
    if (!active) return;
    store().setWsStatus("connecting");
    try {
      ws = new WebSocket(streamWebSocketUrl());
    } catch {
      store().setWsStatus("disconnected");
      return;
    }

    ws.onopen = () => {
      if (!active) return;
      const s = store();
      s.setWsStatus("connected");
      s.setWakingUp(false);
      s.setApiError(null);
    };

    ws.onmessage = (evt) => {
      if (!active) return;
      try {
        const msg = JSON.parse(String(evt.data)) as StreamMessage;
        const s = store();
        if (msg.type === "state") {
          initialLoaded = true;
          s.setWakingUp(false);
          s.setLineState(msg.data as unknown as LineStateResponse);
        } else if (msg.type === "metrics") {
          s.setMetrics(msg.data as unknown as MetricsResponse);
        } else if (msg.type === "bottleneck") {
          s.setBottleneck(msg.data as unknown as BottleneckResponse);
        } else if (msg.type === "incident") {
          s.upsertIncident(msg.data as unknown as IncidentRecord);
        } else if (msg.type === "event") {
          s.pushLiveEvent(msg.data as unknown as LineEvent);
        }
      } catch {
        // Ignore malformed frame safely.
      }
    };

    ws.onclose = () => {
      if (!active) return;
      store().setWsStatus("disconnected");
      reconnectTimer = window.setTimeout(connectWs, WS_RECONNECT_DELAY_MS);
    };
  }

  connectWs();

  return () => {
    active = false;
    if (initialRetryTimer !== undefined) {
      window.clearTimeout(initialRetryTimer);
    }
    window.clearInterval(healthTimer);
    window.clearInterval(hbBatchTimer);
    if (reconnectTimer !== undefined) {
      window.clearTimeout(reconnectTimer);
    }
    if (ws) {
      ws.close();
    }
  };
}

let activeReplayRequestSeq = 0;

/**
 * Loads historical /state, /metrics and /bottleneck for `asOfTs` into the replay slice.
 * Live WebSocket updates keep streaming cleanly into the base store behind replay mode.
 */
export async function loadReplaySnapshot(asOfTs: number): Promise<void> {
  const reqSeq = ++activeReplayRequestSeq;
  useTwinStore.getState().setReplayLoading(asOfTs);
  try {
    const [lineState, metrics, bottleneck] = await Promise.all([
      fetchState(asOfTs),
      fetchMetrics(asOfTs),
      fetchBottleneck(asOfTs),
    ]);
    if (reqSeq !== activeReplayRequestSeq) return;
    useTwinStore.getState().setReplayData({ asOfTs, lineState, metrics, bottleneck });
  } catch (err) {
    if (reqSeq !== activeReplayRequestSeq) return;
    useTwinStore
      .getState()
      .setReplayError(asOfTs, err instanceof Error ? err.message : String(err));
  }
}

export function backToLive(): void {
  activeReplayRequestSeq += 1;
  useTwinStore.getState().exitReplay();
}

export function showOnFloorAtTime(machineId: string, asOfTs?: number | null): void {
  const s = useTwinStore.getState();
  s.jumpToFloorAt(machineId, asOfTs);
  if (
    asOfTs !== null &&
    asOfTs !== undefined &&
    s.lineState?.as_of_ts &&
    asOfTs < s.lineState.as_of_ts - 1000
  ) {
    void loadReplaySnapshot(asOfTs);
  }
}
