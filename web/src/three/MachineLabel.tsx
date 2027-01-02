import { Html } from "@react-three/drei";
import type { StateVisualSpec } from "../lib/stateVisuals";
import type { M4VerdictStamp } from "../store/useTwinStore";
import type { MachineSnapshot } from "../types/contracts";

interface MachineLabelProps {
  machine: MachineSnapshot;
  isStale: boolean;
  isBottleneck: boolean;
  visual: StateVisualSpec;
  m4Verdict: M4VerdictStamp | null;
  hovered: boolean;
}

export function MachineLabel({
  machine,
  isStale,
  isBottleneck,
  visual,
  m4Verdict,
  hovered,
}: MachineLabelProps) {
  return (
    <Html position={[0, 3.05, 0]} center distanceFactor={16} zIndexRange={[10, 0]}>
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 2,
          pointerEvents: "none",
          whiteSpace: "nowrap",
          fontFamily: "var(--font-body)",
        }}
      >
        <div
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 4,
            padding: "2px 6px",
            border: "1.5px solid #2b2e43",
            background: isStale ? "#dbd8c9" : visual.badgeBgHex,
            color: isStale ? "#3d405b" : visual.badgeInkHex,
            fontSize: 10,
            fontWeight: 700,
            letterSpacing: "0.02em",
          }}
        >
          <span>{machine.machine_id}</span>
          <span>{isStale ? "?" : machine.state}</span>
        </div>
        {isBottleneck && (
          <div
            style={{
              padding: "1px 5px",
              background: "#9c3d26",
              color: "#f4f1de",
              border: "1px solid #f4f1de",
              fontSize: 9,
              fontWeight: 800,
            }}
          >
            Bottleneck
          </div>
        )}
        {machine.current_unit_id && (
          <div
            style={{
              padding: "1px 5px",
              background: "#f4f1de",
              color: "#3d405b",
              border: "1px solid #3d405b",
              fontFamily: "var(--font-mono)",
              fontSize: 9,
              fontWeight: 700,
            }}
          >
            {machine.current_unit_id}
          </div>
        )}
        {machine.machine_id === "M4" && m4Verdict && (
          <div
            style={{
              padding: "1px 5px",
              background: m4Verdict.verdict === "ok" ? "#48705d" : "#9c3d26",
              color: "#f4f1de",
              border: "1px solid #f4f1de",
              fontFamily: "var(--font-mono)",
              fontSize: 9,
              fontWeight: 800,
            }}
          >
            {m4Verdict.unitId}: {m4Verdict.verdict.toUpperCase()}
          </div>
        )}
        {hovered && (
          <div
            style={{
              marginTop: 2,
              padding: "3px 6px",
              background: "#2b2e43",
              color: "#f4f1de",
              border: "1px solid #f2cc8f",
              fontSize: 9,
            }}
          >
            Outbox: {machine.outbox_depth ?? "—"} · Click to inspect
          </div>
        )}
      </div>
    </Html>
  );
}
