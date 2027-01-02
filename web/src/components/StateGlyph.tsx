import { CircleHelp, OctagonAlert, Pause, Play, Wrench, X } from "lucide-react";
import type { MachineState } from "../types/contracts";

interface StateGlyphProps {
  state: MachineState;
  stale?: boolean;
  size?: number;
}

/**
 * Distinct shape icon paired with every machine state so state is never conveyed by color alone.
 */
export function StateGlyph({ state, stale, size = 14 }: StateGlyphProps) {
  const eff: MachineState = stale ? "UNKNOWN" : state;
  switch (eff) {
    case "PRODUCING":
      return <Play size={size} strokeWidth={2.2} aria-hidden="true" />;
    case "STARVED":
      return <Pause size={size} strokeWidth={2.2} aria-hidden="true" />;
    case "BLOCKED":
      return <OctagonAlert size={size} strokeWidth={2.2} aria-hidden="true" />;
    case "DOWN":
      return <X size={size} strokeWidth={2.6} aria-hidden="true" />;
    case "SETUP":
      return <Wrench size={size} strokeWidth={2.2} aria-hidden="true" />;
    case "UNKNOWN":
    default:
      return <CircleHelp size={size} strokeWidth={2.2} aria-hidden="true" />;
  }
}
