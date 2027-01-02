/**
 * Placeholder station metadata mirroring `config/line.yaml`.
 * There is no GET /config endpoint in core/app.py, so these descriptors are
 * explicitly labelled as placeholders whenever shown.
 */

export interface PlaceholderMachineMeta {
  id: string;
  shortRole: string;
  placeholderName: string;
  nominalCycleMs: number;
  hasInlineGauge: boolean;
}

export const PLACEHOLDER_LINE_CONFIG = {
  isPlaceholder: true,
  shiftDurationMs: 28_800_000, // 8h placeholder from config/line.yaml
  plannedBreaks: [
    {
      id: "break_midshift",
      label: "Mid-shift break (placeholder)",
      startOffsetMs: 14_400_000, // 4h into shift
      durationMs: 900_000, // 15 min
    },
  ],
  machines: [
    {
      id: "M1",
      shortRole: "Blank feeder",
      placeholderName: "Station 1 - Blank Feeder (Placeholder)",
      nominalCycleMs: 4000,
      hasInlineGauge: false,
    },
    {
      id: "M2",
      shortRole: "Forming press",
      placeholderName: "Station 2 - Primary Forming (Placeholder)",
      nominalCycleMs: 4000,
      hasInlineGauge: false,
    },
    {
      id: "M3",
      shortRole: "Machining core",
      placeholderName: "Station 3 - Machining Core (Placeholder)",
      nominalCycleMs: 4200,
      hasInlineGauge: false,
    },
    {
      id: "M4",
      shortRole: "Inline gauge",
      placeholderName: "Station 4 - Secondary Processing & Inline Gauge (Placeholder)",
      nominalCycleMs: 4000,
      hasInlineGauge: true,
    },
    {
      id: "M5",
      shortRole: "Finishing & exit",
      placeholderName: "Station 5 - Finishing & Exit (Placeholder)",
      nominalCycleMs: 4000,
      hasInlineGauge: false,
    },
  ] satisfies PlaceholderMachineMeta[],
  buffers: [
    { id: "B1", upstream: "M1", downstream: "M2", capacity: 6 },
    { id: "B2", upstream: "M2", downstream: "M3", capacity: 6 },
    { id: "B3", upstream: "M3", downstream: "M4", capacity: 6 },
    { id: "B4", upstream: "M4", downstream: "M5", capacity: 6 },
  ],
} as const;

export function getPlaceholderMachine(machineId: string): PlaceholderMachineMeta | undefined {
  return PLACEHOLDER_LINE_CONFIG.machines.find((m) => m.id === machineId);
}

export const INITIAL_RETRY_DELAYS_MS = [2000, 4000, 8000, 15000, 15000, 15000, 15000, 15000];
export const HEALTH_KEEPALIVE_INTERVAL_MS = 5 * 60 * 1000;
export const WS_RECONNECT_DELAY_MS = 1500;
export const ASK_RATE_LIMIT_PER_MIN = 10;
export const MAX_EVENTS_API_LIMIT = 500;
export const INCIDENT_LOOKBACK_MS = 5 * 60 * 1000; // opened_ts - 5 min
