import { ArrowRight } from "lucide-react";
import { formatMsAsSec, formatPct } from "../../lib/format";
import type { BottleneckResponse } from "../../types/contracts";
import styles from "./BottleneckCompare.module.css";

interface BottleneckCompareProps {
  bottleneck: BottleneckResponse | null;
  machineIds: string[];
}

export function BottleneckCompare({ bottleneck, machineIds }: BottleneckCompareProps) {
  const ordered = machineIds.length > 0 ? machineIds : ["M1", "M2", "M3", "M4", "M5"];
  const reported =
    bottleneck?.status === "verdict" ? bottleneck.reported_bottleneck_machine_id : null;
  const pending = bottleneck?.pending_candidate_machine_id ?? null;

  const agreementLabel = !bottleneck
    ? "—"
    : bottleneck.agreement === true
      ? "Methods Agree"
      : bottleneck.agreement === false
        ? "Methods Disagree"
        : "No Agreement / Partial Verdict";

  const agreementCls =
    bottleneck?.agreement === true
      ? styles.agree
      : bottleneck?.agreement === false
        ? styles.disagree
        : styles.partial;

  const arrows = bottleneck?.method_b.arrows ?? [];

  // Mini SVG geometry for M1–M5 arrow diagram
  const width = 560;
  const height = 104;
  const step = ordered.length > 1 ? (width - 100) / (ordered.length - 1) : 0;
  const xFor = (id: string) => {
    const idx = ordered.indexOf(id);
    return idx >= 0 ? 50 + idx * step : 50;
  };

  return (
    <section className={styles.wrap} aria-label="Bottleneck Detection">
      <div className={styles.header}>
        <div>
          <h3>Bottleneck verdict &amp; method comparison</h3>
          <span className={styles.meta}>
            Window: {bottleneck ? formatMsAsSec(bottleneck.window_ms) : "—"} · Persistence rule:{" "}
            {Math.round((bottleneck?.persistence_ms ?? 30000) / 1000)}s hysteresis
          </span>
        </div>
        <span className={`${styles.agreePill} ${agreementCls}`}>{agreementLabel}</span>
      </div>

      {/* Reported verdict + pending */}
      <div className={styles.cards}>
        <div className={styles.card}>
          <span className={styles.label}>Reported bottleneck</span>
          <div className={styles.bigVal}>
            {bottleneck
              ? bottleneck.status === "no_verdict" || !reported
                ? "NO VERDICT"
                : reported
              : "—"}
          </div>
          <span className={styles.sub}>
            {pending
              ? `Pending shift → ${pending} (${Math.round((bottleneck?.persistence_ms ?? 30000) / 1000)}s hysteresis)`
              : "Twin core inference"}
          </span>
        </div>

        <div className={styles.card}>
          <span className={styles.label}>Method A (Active period)</span>
          <div className={styles.methodVal}>
            {bottleneck
              ? bottleneck.method_a.status === "no_verdict"
                ? `NO VERDICT (${bottleneck.method_a.reason ?? "unknown"})`
                : bottleneck.method_a.bottleneck_machine_id ?? "NO VERDICT"
              : "—"}
          </div>
          <span className={styles.sub}>
            {bottleneck?.method_a.shift_count !== undefined
              ? `Momentary shifts: ${bottleneck.method_a.shift_count}`
              : "Longest uninterrupted active state"}
          </span>
        </div>

        <div className={styles.card}>
          <span className={styles.label}>Method B (Starvation / blocking arrows)</span>
          <div className={styles.methodVal}>
            {bottleneck
              ? bottleneck.method_b.status === "no_verdict"
                ? `NO VERDICT (${bottleneck.method_b.reason ?? "none"})`
                : bottleneck.method_b.bottleneck_machine_id ?? "NO VERDICT"
              : "—"}
          </div>
          <span className={styles.sub}>
            {arrows.length > 0
              ? arrows.map((a) => `${a.from_machine_id}→${a.to_machine_id}`).join(" ")
              : "No directional arrows in window"}
          </span>
        </div>
      </div>

      {/* Mini serial line diagram drawing Method B arrows */}
      <div className={styles.diagramBox}>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className={styles.svg}
          role="img"
          aria-label="Method B directional bottleneck arrows across M1 to M5"
        >
          <defs>
            <marker
              id="bn-arrow"
              markerWidth="8"
              markerHeight="8"
              refX="7"
              refY="4"
              orient="auto"
            >
              <polygon points="0 0, 8 4, 0 8" fill="#9c3d26" />
            </marker>
          </defs>

          {/* Base serial connector */}
          <line
            x1={50}
            y1={64}
            x2={50 + step * (ordered.length - 1)}
            y2={64}
            stroke="#3d405b"
            strokeWidth={1.5}
          />

          {/* Method B arrows */}
          {arrows.map((arrow) => {
            const x1 = xFor(arrow.from_machine_id);
            const x2 = xFor(arrow.to_machine_id);
            const dir = x2 >= x1 ? 1 : -1;
            const sx = x1 + dir * 24;
            const ex = x2 - dir * 24;
            const mid = (sx + ex) / 2;
            return (
              <g key={`${arrow.from_machine_id}-${arrow.to_machine_id}`}>
                <path
                  d={`M ${sx} 44 Q ${mid} 18 ${ex} 44`}
                  fill="none"
                  stroke="#9c3d26"
                  strokeWidth={2.4}
                  markerEnd="url(#bn-arrow)"
                />
                <text
                  x={mid}
                  y={22}
                  textAnchor="middle"
                  fontSize="10"
                  fontWeight="700"
                  fill="#3d405b"
                >
                  B:{formatPct(arrow.from_blocked_share, 0)} / S:{formatPct(arrow.to_starved_share, 0)}
                </text>
              </g>
            );
          })}

          {/* Machine nodes */}
          {ordered.map((mid) => {
            const cx = xFor(mid);
            const isRep = reported === mid;
            const isPend = pending === mid && !isRep;
            const isA = bottleneck?.method_a.bottleneck_machine_id === mid;
            const isB = bottleneck?.method_b.bottleneck_machine_id === mid;
            return (
              <g key={mid}>
                <rect
                  x={cx - 26}
                  y={48}
                  width={52}
                  height={32}
                  fill={isRep ? "#9c3d26" : isPend ? "#f2cc8f" : "#fbf9ee"}
                  stroke="#3d405b"
                  strokeWidth={isRep ? 2.5 : 1.5}
                  strokeDasharray={isPend ? "4 3" : undefined}
                />
                <text
                  x={cx}
                  y={68}
                  textAnchor="middle"
                  fontSize="13"
                  fontWeight="800"
                  fill={isRep ? "#f4f1de" : "#3d405b"}
                >
                  {mid}
                </text>
                {(isA || isB) && (
                  <text
                    x={cx}
                    y={94}
                    textAnchor="middle"
                    fontSize="10"
                    fontWeight="700"
                    fill="#3d405b"
                  >
                    {[isA ? "A" : null, isB ? "B" : null].filter(Boolean).join("+")}
                  </text>
                )}
              </g>
            );
          })}
        </svg>

        {arrows.length > 0 && (
          <div className={styles.arrowList}>
            {arrows.map((a) => (
              <span key={`${a.from_machine_id}-${a.to_machine_id}`} className={styles.arrowTag}>
                {a.from_machine_id} <ArrowRight size={11} /> {a.to_machine_id} (blocked{" "}
                {formatPct(a.from_blocked_share, 0)}, starved {formatPct(a.to_starved_share, 0)})
              </span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
