import { useEffect } from "react";
import { LineRibbon } from "../components/LineRibbon";
import { StatusStrip } from "../components/StatusStrip";
import { EvidenceGraphTab } from "../features/evidence-graph/EvidenceGraphTab";
import { IncidentsTab } from "../features/incidents/IncidentsTab";
import { LiveFloorTab } from "../features/live-floor/LiveFloorTab";
import { PerformanceTab } from "../features/performance/PerformanceTab";
import { UnitTraceTab } from "../features/unit-trace/UnitTraceTab";
import { WhatIfTab } from "../features/what-if/WhatIfTab";
import { parseTabFromHash } from "../lib/useHashTab";
import { startTwinController } from "../store/twinController";
import { useTwinStore } from "../store/useTwinStore";
import { AlertBanners } from "./AlertBanners";
import { AskDrawer } from "./AskDrawer";
import { NavRail } from "./NavRail";
import styles from "./AppShell.module.css";

export function AppShell() {
  const activeTab = useTwinStore((s) => s.activeTab);
  const setActiveTab = useTwinStore((s) => s.setActiveTab);

  useEffect(() => {
    const stop = startTwinController();
    const onHash = () => setActiveTab(parseTabFromHash(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => {
      window.removeEventListener("hashchange", onHash);
      stop();
    };
  }, [setActiveTab]);

  return (
    <div className={styles.shell}>
      <NavRail />
      <div className={styles.body}>
        <StatusStrip />
        <LineRibbon />
        <AlertBanners />
        <main className={styles.main} role="tabpanel">
          {activeTab === "live-floor" && <LiveFloorTab />}
          {activeTab === "evidence-graph" && <EvidenceGraphTab />}
          {activeTab === "performance" && <PerformanceTab />}
          {activeTab === "incidents" && <IncidentsTab />}
          {activeTab === "what-if" && <WhatIfTab />}
          {activeTab === "unit-trace" && <UnitTraceTab />}
        </main>
      </div>
      <AskDrawer />
    </div>
  );
}
