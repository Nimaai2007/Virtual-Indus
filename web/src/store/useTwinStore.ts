import { create } from "zustand";
import type {
  BottleneckResponse,
  IncidentRecord,
  InspectionVerdict,
  LineEvent,
  LineStateResponse,
  MetricsResponse,
} from "../types/contracts";
import type { AppTab } from "../lib/useHashTab";
import { parseTabFromHash, writeTabToHash } from "../lib/useHashTab";

export type WsStatus = "connecting" | "connected" | "disconnected";

export interface PacketPulse {
  id: string;
  machineId: string;
  eventType: LineEvent["type"];
  ts: number;
  wallMs: number;
  batchedCount: number;
}

export interface M4VerdictStamp {
  unitId: string;
  verdict: InspectionVerdict;
  score: number;
  ts: number;
  eventId: string;
}

export interface ReplayState {
  active: boolean;
  asOfTs: number | null;
  loading: boolean;
  error: string | null;
  lineState: LineStateResponse | null;
  metrics: MetricsResponse | null;
  bottleneck: BottleneckResponse | null;
}

export interface TwinStoreState {
  // Core live snapshots from twin core
  lineState: LineStateResponse | null;
  metrics: MetricsResponse | null;
  bottleneck: BottleneckResponse | null;
  incidents: IncidentRecord[];
  events: LineEvent[];
  nonHeartbeatEvents: LineEvent[];
  lastHeartbeatWallByMachine: Record<string, number>;
  lastM4Verdict: M4VerdictStamp | null;
  packets: PacketPulse[];
  heartbeatPendingByMachine: Record<string, number>;

  // Connection & status
  wsStatus: WsStatus;
  wakingUp: boolean;
  apiError: string | null;

  // Replay (time scrubber)
  replay: ReplayState;

  // Navigation & cross-tab selection
  activeTab: AppTab;
  selectedMachineId: string | null;
  selectedIncidentId: string | null;
  focusedEventId: string | null;
  askDrawerOpen: boolean;

  // Actions
  setLineState: (state: LineStateResponse) => void;
  setMetrics: (metrics: MetricsResponse) => void;
  setBottleneck: (bottleneck: BottleneckResponse) => void;
  setIncidents: (incidents: IncidentRecord[]) => void;
  upsertIncident: (incident: IncidentRecord) => void;
  setInitialEvents: (events: LineEvent[]) => void;
  pushLiveEvent: (event: LineEvent) => void;
  prunePackets: (nowWallMs: number) => void;
  flushHeartbeatBatch: (nowWallMs: number) => void;

  setWsStatus: (status: WsStatus) => void;
  setWakingUp: (wakingUp: boolean) => void;
  setApiError: (error: string | null) => void;

  setReplayLoading: (asOfTs: number) => void;
  setReplayData: (data: {
    asOfTs: number;
    lineState: LineStateResponse;
    metrics: MetricsResponse;
    bottleneck: BottleneckResponse;
  }) => void;
  setReplayError: (asOfTs: number, error: string) => void;
  exitReplay: () => void;

  setActiveTab: (tab: AppTab) => void;
  setSelectedMachineId: (machineId: string | null) => void;
  setSelectedIncidentId: (incidentId: string | null) => void;
  jumpToEvidenceEvent: (eventId: string) => void;
  clearFocusedEvent: () => void;
  jumpToFloorAt: (machineId: string, asOfTs?: number | null) => void;
  setAskDrawerOpen: (open: boolean) => void;
  toggleAskDrawer: () => void;
  resetForTests: () => void;
}

const MAX_LIVE_EVENTS = 300;
const MAX_ACTIVE_PACKETS = 36;
const PACKET_TTL_MS = 1600;

let packetCounter = 0;

function initialTab(): AppTab {
  if (typeof window === "undefined") return "live-floor";
  return parseTabFromHash(window.location.hash);
}

const INITIAL_REPLAY: ReplayState = {
  active: false,
  asOfTs: null,
  loading: false,
  error: null,
  lineState: null,
  metrics: null,
  bottleneck: null,
};

function mergeEvents(existing: LineEvent[], incoming: LineEvent[]): LineEvent[] {
  const seen = new Set<string>();
  const out: LineEvent[] = [];
  for (const ev of [...existing, ...incoming]) {
    if (!seen.has(ev.event_id)) {
      seen.add(ev.event_id);
      out.push(ev);
    }
  }
  out.sort((a, b) => a.ts - b.ts || a.seq - b.seq);
  return out.length > MAX_LIVE_EVENTS ? out.slice(-MAX_LIVE_EVENTS) : out;
}

export const useTwinStore = create<TwinStoreState>((set) => ({
  lineState: null,
  metrics: null,
  bottleneck: null,
  incidents: [],
  events: [],
  nonHeartbeatEvents: [],
  lastHeartbeatWallByMachine: {},
  lastM4Verdict: null,
  packets: [],
  heartbeatPendingByMachine: {},

  wsStatus: "connecting",
  wakingUp: false,
  apiError: null,

  replay: INITIAL_REPLAY,

  activeTab: initialTab(),
  selectedMachineId: null,
  selectedIncidentId: null,
  focusedEventId: null,
  askDrawerOpen: false,

  setLineState: (lineState) => set({ lineState }),
  setMetrics: (metrics) => set({ metrics }),
  setBottleneck: (bottleneck) => set({ bottleneck }),
  setIncidents: (incidents) =>
    set((prev) => ({
      incidents,
      selectedIncidentId:
        prev.selectedIncidentId && incidents.some((i) => i.incident_id === prev.selectedIncidentId)
          ? prev.selectedIncidentId
          : incidents[0]?.incident_id ?? null,
    })),
  upsertIncident: (updated) =>
    set((prev) => {
      const idx = prev.incidents.findIndex((i) => i.incident_id === updated.incident_id);
      const next =
        idx >= 0
          ? prev.incidents.map((item, i) => (i === idx ? updated : item))
          : [updated, ...prev.incidents];
      return {
        incidents: next,
        selectedIncidentId: prev.selectedIncidentId ?? updated.incident_id,
      };
    }),
  setInitialEvents: (events) =>
    set((prev) => {
      const merged = mergeEvents(prev.events, events);
      let m4Verdict = prev.lastM4Verdict;
      for (const ev of merged) {
        if (ev.type === "inspection" && ev.machine_id === "M4" && ev.payload.unit_id) {
          m4Verdict = {
            unitId: ev.payload.unit_id,
            verdict: ev.payload.verdict,
            score: ev.payload.score,
            ts: ev.ts,
            eventId: ev.event_id,
          };
        }
      }
      return {
        events: merged,
        nonHeartbeatEvents: merged.filter((ev) => ev.type !== "heartbeat"),
        lastM4Verdict: m4Verdict,
      };
    }),
  pushLiveEvent: (ev) =>
    set((prev) => {
      const nowWall = Date.now();
      const events = mergeEvents(prev.events, [ev]);
      const nextHbWall =
        ev.type === "heartbeat"
          ? { ...prev.lastHeartbeatWallByMachine, [ev.machine_id]: nowWall }
          : prev.lastHeartbeatWallByMachine;

      let nextM4Verdict = prev.lastM4Verdict;
      if (ev.type === "inspection" && ev.machine_id === "M4" && ev.payload.unit_id) {
        nextM4Verdict = {
          unitId: ev.payload.unit_id,
          verdict: ev.payload.verdict,
          score: ev.payload.score,
          ts: ev.ts,
          eventId: ev.event_id,
        };
      }

      // Batch heartbeats so the 3D scene stays calm; non-heartbeat events animate directly.
      // Intentionally preserve `nonHeartbeatEvents` reference so the OEG never rerenders on heartbeats.
      if (ev.type === "heartbeat") {
        const pendingCount = (prev.heartbeatPendingByMachine[ev.machine_id] ?? 0) + 1;
        return {
          events,
          lastHeartbeatWallByMachine: nextHbWall,
          lastM4Verdict: nextM4Verdict,
          heartbeatPendingByMachine: {
            ...prev.heartbeatPendingByMachine,
            [ev.machine_id]: pendingCount,
          },
        };
      }

      const freshPackets = prev.packets.filter((p) => nowWall - p.wallMs < PACKET_TTL_MS);
      packetCounter += 1;
      freshPackets.push({
        id: `pkt-${packetCounter}-${ev.event_id}`,
        machineId: ev.machine_id,
        eventType: ev.type,
        ts: ev.ts,
        wallMs: nowWall,
        batchedCount: 1,
      });

      return {
        events,
        nonHeartbeatEvents: mergeEvents(prev.nonHeartbeatEvents, [ev]),
        lastHeartbeatWallByMachine: nextHbWall,
        lastM4Verdict: nextM4Verdict,
        packets:
          freshPackets.length > MAX_ACTIVE_PACKETS
            ? freshPackets.slice(-MAX_ACTIVE_PACKETS)
            : freshPackets,
      };
    }),
  prunePackets: (nowWallMs) =>
    set((prev) => {
      if (prev.packets.length === 0) return prev;
      const kept = prev.packets.filter((p) => nowWallMs - p.wallMs < PACKET_TTL_MS);
      return kept.length === prev.packets.length ? prev : { packets: kept };
    }),
  flushHeartbeatBatch: (nowWallMs) =>
    set((prev) => {
      const entries = Object.entries(prev.heartbeatPendingByMachine);
      if (entries.length === 0) return prev;
      const freshPackets = prev.packets.filter((p) => nowWallMs - p.wallMs < PACKET_TTL_MS);
      for (const [machineId, count] of entries) {
        if (count <= 0) continue;
        packetCounter += 1;
        freshPackets.push({
          id: `hb-${packetCounter}-${machineId}`,
          machineId,
          eventType: "heartbeat",
          ts: nowWallMs,
          wallMs: nowWallMs,
          batchedCount: count,
        });
      }
      return {
        heartbeatPendingByMachine: {},
        packets:
          freshPackets.length > MAX_ACTIVE_PACKETS
            ? freshPackets.slice(-MAX_ACTIVE_PACKETS)
            : freshPackets,
      };
    }),

  setWsStatus: (wsStatus) => set({ wsStatus }),
  setWakingUp: (wakingUp) => set({ wakingUp }),
  setApiError: (apiError) => set({ apiError }),

  setReplayLoading: (asOfTs) =>
    set((prev) => ({
      replay: { ...prev.replay, active: true, asOfTs, loading: true, error: null },
    })),
  setReplayData: ({ asOfTs, lineState, metrics, bottleneck }) =>
    set({
      replay: {
        active: true,
        asOfTs,
        loading: false,
        error: null,
        lineState,
        metrics,
        bottleneck,
      },
    }),
  setReplayError: (asOfTs, error) =>
    set((prev) => ({
      replay: { ...prev.replay, active: true, asOfTs, loading: false, error },
    })),
  exitReplay: () => set({ replay: INITIAL_REPLAY }),

  setActiveTab: (activeTab) => {
    if (typeof window !== "undefined") {
      writeTabToHash(activeTab);
    }
    set({ activeTab });
  },
  setSelectedMachineId: (selectedMachineId) => set({ selectedMachineId }),
  setSelectedIncidentId: (selectedIncidentId) => set({ selectedIncidentId }),
  jumpToEvidenceEvent: (eventId) => {
    if (typeof window !== "undefined") {
      writeTabToHash("evidence-graph");
    }
    set((prev) => {
      const owner = prev.incidents.find(
        (inc) =>
          (inc.evidence_event_ids ?? []).includes(eventId) ||
          (inc.exposure_comparisons ?? []).some((e) =>
            (e.supporting_event_ids ?? []).includes(eventId)
          )
      );
      return {
        activeTab: "evidence-graph",
        focusedEventId: eventId,
        selectedIncidentId: owner ? owner.incident_id : prev.selectedIncidentId,
      };
    });
  },
  clearFocusedEvent: () => set({ focusedEventId: null }),
  jumpToFloorAt: (machineId) => {
    if (typeof window !== "undefined") {
      writeTabToHash("live-floor");
    }
    set({ activeTab: "live-floor", selectedMachineId: machineId });
  },
  setAskDrawerOpen: (askDrawerOpen) => set({ askDrawerOpen }),
  toggleAskDrawer: () => set((prev) => ({ askDrawerOpen: !prev.askDrawerOpen })),
  resetForTests: () =>
    set({
      lineState: null,
      metrics: null,
      bottleneck: null,
      incidents: [],
      events: [],
      nonHeartbeatEvents: [],
      lastHeartbeatWallByMachine: {},
      lastM4Verdict: null,
      packets: [],
      heartbeatPendingByMachine: {},
      wsStatus: "connecting",
      wakingUp: false,
      apiError: null,
      replay: INITIAL_REPLAY,
      activeTab: "live-floor",
      selectedMachineId: null,
      selectedIncidentId: null,
      focusedEventId: null,
      askDrawerOpen: false,
    }),
}));
