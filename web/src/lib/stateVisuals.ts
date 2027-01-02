import type { MachineState } from "../types/contracts";

export interface StateVisualSpec {
  state: MachineState;
  label: string;
  fillHex: string;
  tintHex: string;
  badgeBgHex: string;
  badgeInkHex: string;
  strokeHex: string;
  cueDescription: string;
  threeColorHex: string;
  hatched: boolean;
  dashed: boolean;
}

/**
 * Shared palette & shape/motion specifications so every 2D and 3D view
 * distinguishes states by color AND shape or motion.
 */
export const STATE_VISUALS: Record<MachineState, StateVisualSpec> = {
  PRODUCING: {
    state: "PRODUCING",
    label: "PRODUCING",
    fillHex: "#81b29a",
    tintHex: "#dce9e1",
    badgeBgHex: "#48705d",
    badgeInkHex: "#f4f1de",
    strokeHex: "#3d405b",
    cueDescription: "Parts moving, tool animating",
    threeColorHex: "#81b29a",
    hatched: false,
    dashed: false,
  },
  STARVED: {
    state: "STARVED",
    label: "STARVED",
    fillHex: "#f2cc8f",
    tintHex: "#f8ebd1",
    badgeBgHex: "#f2cc8f",
    badgeInkHex: "#3d405b",
    strokeHex: "#3d405b",
    cueDescription: "Empty input tray, slow breathing outline",
    threeColorHex: "#f2cc8f",
    hatched: false,
    dashed: false,
  },
  BLOCKED: {
    state: "BLOCKED",
    label: "BLOCKED",
    fillHex: "#e07a5f",
    tintHex: "#f5dbd3",
    badgeBgHex: "#e07a5f",
    badgeInkHex: "#2b2e43",
    strokeHex: "#3d405b",
    cueDescription: "Stacked output, stop bar",
    threeColorHex: "#e07a5f",
    hatched: false,
    dashed: false,
  },
  DOWN: {
    state: "DOWN",
    label: "DOWN",
    fillHex: "#9c3d26",
    tintHex: "#ead0c9",
    badgeBgHex: "#9c3d26",
    badgeInkHex: "#f4f1de",
    strokeHex: "#2b2e43",
    cueDescription: "Tool frozen, flashing beacon, cross icon",
    threeColorHex: "#9c3d26",
    hatched: false,
    dashed: false,
  },
  SETUP: {
    state: "SETUP",
    label: "SETUP",
    fillHex: "#6b6e90",
    tintHex: "#dfe0ea",
    badgeBgHex: "#3d405b",
    badgeInkHex: "#f4f1de",
    strokeHex: "#3d405b",
    cueDescription: "Wrench icon, guard open",
    threeColorHex: "#6b6e90",
    hatched: false,
    dashed: false,
  },
  UNKNOWN: {
    state: "UNKNOWN",
    label: "UNKNOWN",
    fillHex: "#dbd8c9",
    tintHex: "#e8e6dc",
    badgeBgHex: "#dbd8c9",
    badgeInkHex: "#3d405b",
    strokeHex: "#3d405b",
    cueDescription: "Hatched wireframe, question icon, no animation",
    threeColorHex: "#b8b5a7",
    hatched: true,
    dashed: true,
  },
};

export const EVENT_PACKET_COLORS: Record<string, string> = {
  heartbeat: "#81b29a",
  state_change: "#f2cc8f",
  cycle_complete: "#f4f1de",
  unit_started: "#dfe0ea",
  anomaly: "#e07a5f",
  inspection: "#c99c52",
  data_quality: "#9c3d26",
};

export function getStateVisual(state: MachineState, stale?: boolean): StateVisualSpec {
  if (stale) {
    return STATE_VISUALS.UNKNOWN;
  }
  return STATE_VISUALS[state] ?? STATE_VISUALS.UNKNOWN;
}
