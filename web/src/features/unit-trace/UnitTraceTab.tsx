import { Search } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useState } from "react";
import { PanelState } from "../../components/PanelState";
import { fetchTraceUnits, type UnitTraceItem } from "../../lib/api";
import { useTwinStore } from "../../store/useTwinStore";
import type { InspectionVerdict } from "../../types/contracts";
import { UnitSwimlane } from "./UnitSwimlane";
import styles from "./UnitTraceTab.module.css";

export function UnitTraceTab() {
  const lineState = useTwinStore((s) => s.lineState);
  const machineOrder = lineState?.machines.map((m) => m.machine_id) ?? [
    "M1",
    "M2",
    "M3",
    "M4",
    "M5",
  ];

  const [query, setQuery] = useState("");
  const [verdictFilter, setVerdictFilter] = useState<"" | InspectionVerdict>("");
  const [machineFilter, setMachineFilter] = useState("");
  const [traces, setTraces] = useState<UnitTraceItem[]>([]);
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runSearch = useCallback(
    async (opts?: { q?: string; v?: "" | InspectionVerdict; m?: string }) => {
      const q = opts?.q ?? query;
      const v = opts?.v ?? verdictFilter;
      const m = opts?.m ?? machineFilter;
      setLoading(true);
      setError(null);
      try {
        const unitIds = q
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        const rows = await fetchTraceUnits({
          unitIds: unitIds.length > 0 ? unitIds : undefined,
          machineId: m || null,
          verdict: v || null,
          limit: 60,
        });
        setTraces(rows);
        setSelectedUnitId((prev) =>
          prev && rows.some((r) => r.unit_id === prev) ? prev : rows[0]?.unit_id ?? null
        );
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    },
    [query, verdictFilter, machineFilter]
  );

  useEffect(() => {
    void runSearch({ q: "", v: "", m: "" });
  }, []);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void runSearch();
  }

  const activeTrace = traces.find((t) => t.unit_id === selectedUnitId) ?? traces[0] ?? null;

  return (
    <div className={styles.page}>
      <div className={styles.head}>
        <h2>Unit trace</h2>
        <span className={styles.sub}>
          Genealogy swimlane across M1–M5 from <code className="mono">/trace-units</code>, marking inferred FIFO visits and inspection verdicts.
        </span>
      </div>

      <form className={styles.filters} onSubmit={handleSubmit}>
        <div className={styles.searchWrap}>
          <Search size={14} strokeWidth={2.2} aria-hidden="true" />
          <input
            type="text"
            className={styles.searchInput}
            placeholder="Search unit ID(s), comma-separated (e.g. U-12)"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search unit ID"
          />
        </div>

        <select
          className="vi-input"
          value={verdictFilter}
          onChange={(e) => setVerdictFilter(e.target.value as "" | InspectionVerdict)}
          aria-label="Filter by verdict"
        >
          <option value="">All verdicts</option>
          <option value="ok">OK</option>
          <option value="defect">DEFECT</option>
        </select>

        <select
          className="vi-input"
          value={machineFilter}
          onChange={(e) => setMachineFilter(e.target.value)}
          aria-label="Filter by machine"
        >
          <option value="">All machines</option>
          {machineOrder.map((mid) => (
            <option key={mid} value={mid}>
              {mid}
            </option>
          ))}
        </select>

        <button type="submit" className="vi-btn vi-btn-indigo" disabled={loading}>
          {loading ? "Searching…" : "Trace"}
        </button>
      </form>

      {error && <PanelState kind="error" title="Could not trace units" detail={error} />}

      {!loading && traces.length === 0 && !error && (
        <PanelState
          kind="empty"
          title="No matching unit visits found"
          detail="Units appear as machines complete cycles and report unit_id events."
        />
      )}

      {traces.length > 0 && (
        <div className={styles.grid}>
          <aside className={styles.list} aria-label="Traced units">
            {traces.map((tr) => {
              const selected = activeTrace?.unit_id === tr.unit_id;
              return (
                <button
                  key={tr.unit_id}
                  type="button"
                  className={`${styles.item} ${selected ? styles.itemActive : ""}`}
                  onClick={() => setSelectedUnitId(tr.unit_id)}
                >
                  <span className="mono"><strong>{tr.unit_id}</strong></span>
                  <span
                    className={`${styles.pill} ${
                      tr.verdict === "defect"
                        ? styles.pillDefect
                        : tr.verdict === "ok"
                          ? styles.pillOk
                          : ""
                    }`}
                  >
                    {tr.verdict ? tr.verdict.toUpperCase() : "—"}
                  </span>
                  <span className={styles.count}>{tr.visits.length} visits</span>
                </button>
              );
            })}
          </aside>

          {activeTrace && (
            <UnitSwimlane trace={activeTrace} machineOrder={machineOrder} />
          )}
        </div>
      )}
    </div>
  );
}
