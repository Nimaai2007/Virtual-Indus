import {
  Activity,
  AlertOctagon,
  Boxes,
  FlaskConical,
  GitFork,
  Route,
} from "lucide-react";
import type { ComponentType } from "react";
import type { AppTab } from "../lib/useHashTab";
import { useTwinStore } from "../store/useTwinStore";
import styles from "./NavRail.module.css";

interface NavItem {
  id: AppTab;
  label: string;
  shortLabel: string;
  Icon: ComponentType<{ size?: number; strokeWidth?: number }>;
}

const NAV_ITEMS: NavItem[] = [
  { id: "live-floor", label: "Live floor", shortLabel: "Floor", Icon: Boxes },
  { id: "evidence-graph", label: "Evidence graph", shortLabel: "Graph", Icon: GitFork },
  { id: "performance", label: "Performance", shortLabel: "Perf", Icon: Activity },
  { id: "incidents", label: "Incidents", shortLabel: "Incidents", Icon: AlertOctagon },
  { id: "what-if", label: "What-if lab", shortLabel: "What-if", Icon: FlaskConical },
  { id: "unit-trace", label: "Unit trace", shortLabel: "Trace", Icon: Route },
];

export function NavRail() {
  const activeTab = useTwinStore((s) => s.activeTab);
  const setActiveTab = useTwinStore((s) => s.setActiveTab);
  const openCount = useTwinStore(
    (s) => s.incidents.filter((i) => !i.status || i.status !== "resolved").length
  );

  return (
    <aside className={styles.rail} aria-label="Primary navigation">
      <div className={styles.brandBlock}>
        <svg
          width="24"
          height="24"
          viewBox="0 0 24 24"
          fill="none"
          aria-hidden="true"
          className={styles.mark}
        >
          <rect x="2" y="2" width="20" height="20" stroke="#f4f1de" strokeWidth="1.8" />
          <line x1="6" y1="12" x2="18" y2="12" stroke="#f2cc8f" strokeWidth="1.8" />
          <rect x="5" y="9" width="4" height="6" fill="#81b29a" />
          <rect x="10" y="9" width="4" height="6" fill="#e07a5f" />
          <rect x="15" y="9" width="4" height="6" fill="#f4f1de" />
        </svg>
        <div className={styles.brandText}>
          <span className={styles.title}>Virtual-Indus</span>
          <span className={styles.sub}>Control desk v2</span>
        </div>
      </div>

      <nav className={styles.nav} role="tablist" aria-label="Console views">
        {NAV_ITEMS.map(({ id, label, shortLabel, Icon }) => {
          const active = activeTab === id;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={active}
              data-testid={`nav-tab-${id}`}
              className={`${styles.navBtn} ${active ? styles.active : ""}`}
              onClick={() => setActiveTab(id)}
            >
              <Icon size={17} strokeWidth={active ? 2.3 : 1.9} />
              <span className={styles.fullLabel}>{label}</span>
              <span className={styles.shortLabel}>{shortLabel}</span>
              {id === "incidents" && openCount > 0 && (
                <span className={`${styles.badge} mono`}>{openCount}</span>
              )}
            </button>
          );
        })}
      </nav>

      <div className={styles.footerNote}>
        Advisory twin console. Operator decisions are recorded only — no actuation.
      </div>
    </aside>
  );
}
