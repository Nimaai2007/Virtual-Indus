import { Search } from "lucide-react";
import type { OegNodeType } from "../../lib/buildEvidenceGraph";
import { formatTime } from "../../lib/format";
import type { IncidentRecord } from "../../types/contracts";
import styles from "./OegSidebar.module.css";

const ALL_NODE_TYPES: OegNodeType[] = [
  "machine",
  "event",
  "unit",
  "inspection",
  "incident",
  "association",
  "recommendation",
  "decision",
];

interface OegSidebarProps {
  incidents: IncidentRecord[];
  selectedIncidentId: string | null;
  onSelectIncident: (id: string) => void;
  machineFilter: string;
  onMachineFilter: (mid: string) => void;
  typeFilter: OegNodeType[];
  onToggleType: (t: OegNodeType) => void;
  search: string;
  onSearch: (q: string) => void;
  timeWindowMinutes: number;
  onTimeWindowMinutes: (m: number) => void;
  machineIds: string[];
}

export function OegSidebar({
  incidents,
  selectedIncidentId,
  onSelectIncident,
  machineFilter,
  onMachineFilter,
  typeFilter,
  onToggleType,
  search,
  onSearch,
  timeWindowMinutes,
  onTimeWindowMinutes,
  machineIds,
}: OegSidebarProps) {
  return (
    <aside className={styles.sidebar} aria-label="Evidence graph controls">
      <div className={styles.section}>
        <h3>Incidents ({incidents.length})</h3>
        <p className={styles.hint}>
          Select an incident to focus its subgraph without loading the entire event log.
        </p>
        {incidents.length === 0 ? (
          <div className={styles.empty}>No incidents reported yet. Showing recent non-heartbeat events.</div>
        ) : (
          <div className={styles.incList}>
            {incidents.map((inc) => {
              const active = inc.incident_id === selectedIncidentId;
              return (
                <button
                  key={inc.incident_id}
                  type="button"
                  className={`${styles.incItem} ${active ? styles.incActive : ""}`}
                  onClick={() => onSelectIncident(inc.incident_id)}
                >
                  <div className={styles.incTop}>
                    <span className="mono">{inc.incident_id}</span>
                    <span className={styles.incMachine}>{inc.affected_machine_id}</span>
                  </div>
                  <strong>{inc.title}</strong>
                  <span className={styles.incMeta}>
                    {inc.trigger} · {formatTime(inc.opened_ts)}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className={styles.section}>
        <h3>Search by ID</h3>
        <div className={styles.searchWrap}>
          <Search size={13} strokeWidth={2.2} aria-hidden="true" />
          <input
            type="text"
            className={styles.searchInput}
            placeholder="Event, unit, INC-…"
            value={search}
            onChange={(e) => onSearch(e.target.value)}
            aria-label="Search evidence graph nodes by ID"
          />
        </div>
      </div>

      <div className={styles.section}>
        <h3>Filters</h3>
        <label className={styles.field}>
          <span>Machine</span>
          <select
            className="vi-input"
            value={machineFilter}
            onChange={(e) => onMachineFilter(e.target.value)}
          >
            <option value="">All machines</option>
            {machineIds.map((mid) => (
              <option key={mid} value={mid}>
                {mid}
              </option>
            ))}
          </select>
        </label>

        <label className={styles.field}>
          <span>Lookback window before incident</span>
          <select
            className="vi-input"
            value={timeWindowMinutes}
            onChange={(e) => onTimeWindowMinutes(Number(e.target.value))}
          >
            <option value={5}>opened_ts − 5 min (default)</option>
            <option value={15}>opened_ts − 15 min</option>
            <option value={30}>opened_ts − 30 min</option>
          </select>
        </label>

        <div className={styles.typeGrid}>
          {ALL_NODE_TYPES.map((t) => {
            const on = typeFilter.includes(t);
            return (
              <button
                key={t}
                type="button"
                className={`${styles.typeChip} ${on ? styles.typeChipActive : ""}`}
                onClick={() => onToggleType(t)}
              >
                {t}
              </button>
            );
          })}
        </div>
      </div>
    </aside>
  );
}
