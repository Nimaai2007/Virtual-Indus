import { List, Maximize2, Network, Play, RotateCcw } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { PanelState } from "../../components/PanelState";
import {
  buildEvidenceGraph,
  computeConnectedPath,
  filterEvidenceGraph,
  type OegGraph,
  type OegNode,
  type OegNodeType,
} from "../../lib/buildEvidenceGraph";
import { useTwinStore } from "../../store/useTwinStore";
import type { LineEvent } from "../../types/contracts";
import { OegDetailPanel } from "./OegDetailPanel";
import { OegListView } from "./OegListView";
import { OegSidebar } from "./OegSidebar";
import { useEvidenceData } from "./useEvidenceData";
import styles from "./EvidenceGraphTab.module.css";

const LazyOegCanvas = lazy(() => import("./OegCanvas"));
const EMPTY_PATH = { nodeIds: new Set<string>(), edgeIds: new Set<string>() };

function graphSignature(g: OegGraph): string {
  const nKey = g.nodes
    .map((n) => `${n.id}|${n.label}|${n.subtitle}|${n.ts ?? ""}|${n.provenance ?? ""}|${n.unresolved ? 1 : 0}`)
    .join(";");
  const eKey = g.edges
    .map((e) => `${e.id}|${e.label}|${e.dashed ? 1 : 0}|${e.insufficientEvidence ? 1 : 0}`)
    .join(";");
  return `${g.focusedIncidentId ?? ""}#${nKey}#${eKey}`;
}

export function EvidenceGraphTab() {
  const incidents = useTwinStore((s) => s.incidents);
  const nonHeartbeatEvents = useTwinStore((s) => s.nonHeartbeatEvents);
  const machineIdsKey = useTwinStore(
    (s) => s.lineState?.machines.map((m) => m.machine_id).join(",") ?? ""
  );
  const selectedIncidentId = useTwinStore((s) => s.selectedIncidentId);
  const setSelectedIncidentId = useTwinStore((s) => s.setSelectedIncidentId);
  const focusedEventId = useTwinStore((s) => s.focusedEventId);
  const clearFocusedEvent = useTwinStore((s) => s.clearFocusedEvent);
  const globalMachineId = useTwinStore((s) => s.selectedMachineId);

  const [machineFilter, setMachineFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState<OegNodeType[]>([]);
  const [search, setSearch] = useState("");
  const [timeWindowMin, setTimeWindowMin] = useState(5);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [fitTrigger, setFitTrigger] = useState(0);
  const [viewMode, setViewMode] = useState<"graph" | "list">(() =>
    typeof window !== "undefined" && window.innerWidth <= 768 ? "list" : "graph"
  );
  const [replaying, setReplaying] = useState(false);
  const [replayStep, setReplayStep] = useState<number | null>(null);

  const activeIncidentId = selectedIncidentId ?? incidents[0]?.incident_id ?? null;
  const activeIncident = useMemo(
    () => incidents.find((i) => i.incident_id === activeIncidentId) ?? null,
    [incidents, activeIncidentId]
  );

  useEffect(() => {
    if (globalMachineId && !machineFilter) {
      setMachineFilter(globalMachineId);
    }
  }, [globalMachineId, machineFilter]);

  const {
    incidentDetail,
    queriedEvents,
    unitVisits,
    unitTraces,
    exposureData,
    fetchError,
    loading,
  } = useEvidenceData(activeIncidentId, activeIncident, timeWindowMin);

  const mergedEvents = useMemo(() => {
    const map = new Map<string, LineEvent>();
    for (const ev of queriedEvents) map.set(ev.event_id, ev);
    for (const ev of nonHeartbeatEvents) map.set(ev.event_id, ev);
    return Array.from(map.values());
  }, [queriedEvents, nonHeartbeatEvents]);

  const machineIds = useMemo(
    () => (machineIdsKey ? machineIdsKey.split(",") : []),
    [machineIdsKey]
  );

  // Stabilize graph object identity when non-visible telemetry ticks arrive.
  const prevGraphRef = useRef<{ sig: string; graph: OegGraph } | null>(null);
  const rawGraph = useMemo(() => {
    const built = buildEvidenceGraph({
      incidents,
      selectedIncidentId: activeIncidentId,
      selectedIncidentDetail: incidentDetail,
      events: mergedEvents,
      unitVisits,
      unitTraces,
      exposureComparisons: exposureData,
      machineIds,
    });
    const sig = graphSignature(built);
    if (prevGraphRef.current && prevGraphRef.current.sig === sig) {
      return prevGraphRef.current.graph;
    }
    prevGraphRef.current = { sig, graph: built };
    return built;
  }, [incidents, activeIncidentId, incidentDetail, mergedEvents, unitVisits, unitTraces, exposureData, machineIds]);

  const filteredGraph = useMemo(
    () =>
      filterEvidenceGraph(rawGraph, {
        machineId: machineFilter || null,
        nodeTypes: typeFilter.length > 0 ? typeFilter : null,
        search,
      }),
    [rawGraph, machineFilter, typeFilter, search]
  );

  useEffect(() => {
    if (!focusedEventId) return;
    const targetId = `event:${focusedEventId}`;
    if (rawGraph.nodes.some((n) => n.id === targetId)) {
      setSelectedNodeId(targetId);
    } else {
      setSearch(focusedEventId);
    }
    clearFocusedEvent();
  }, [focusedEventId, rawGraph.nodes, clearFocusedEvent]);

  const orderedNodes = useMemo(
    () => [...filteredGraph.nodes].sort((a, b) => (a.ts ?? 0) - (b.ts ?? 0) || a.lane - b.lane),
    [filteredGraph.nodes]
  );

  useEffect(() => {
    if (!replaying) return;
    if (replayStep === null || replayStep >= orderedNodes.length) {
      setReplaying(false);
      return;
    }
    const timer = window.setTimeout(() => setReplayStep((s) => (s === null ? null : s + 1)), 650);
    return () => window.clearTimeout(timer);
  }, [replaying, replayStep, orderedNodes.length]);

  const visibleNodeIds = useMemo(
    () => (replayStep === null ? null : new Set(orderedNodes.slice(0, replayStep).map((n) => n.id))),
    [replayStep, orderedNodes]
  );

  const { nodeIds: highlightedNodeIds, edgeIds: highlightedEdgeIds } = useMemo(
    () => (selectedNodeId ? computeConnectedPath(filteredGraph.edges, selectedNodeId) : EMPTY_PATH),
    [filteredGraph.edges, selectedNodeId]
  );

  const handleSelectCanvasNode = useCallback((n: OegNode | null) => {
    setSelectedNodeId(n?.id ?? null);
  }, []);

  const selectedNode: OegNode | null = useMemo(
    () => filteredGraph.nodes.find((n) => n.id === selectedNodeId) ?? null,
    [filteredGraph.nodes, selectedNodeId]
  );

  const toggleType = (t: OegNodeType) =>
    setTypeFilter((prev) => (prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]));

  const stopReplay = () => {
    setReplaying(false);
    setReplayStep(null);
  };

  return (
    <div className={styles.layout}>
      <OegSidebar
        incidents={incidents}
        selectedIncidentId={activeIncidentId}
        onSelectIncident={(id) => {
          setSelectedIncidentId(id);
          setSelectedNodeId(null);
          stopReplay();
        }}
        machineFilter={machineFilter}
        onMachineFilter={setMachineFilter}
        typeFilter={typeFilter}
        onToggleType={toggleType}
        search={search}
        onSearch={setSearch}
        timeWindowMinutes={timeWindowMin}
        onTimeWindowMinutes={setTimeWindowMin}
        machineIds={machineIds.length > 0 ? machineIds : ["M1", "M2", "M3", "M4", "M5"]}
      />
      <div className={styles.main}>
        <div className={styles.toolbar}>
          <div>
            <h2>Operational evidence graph</h2>
            <span className={styles.subtitle}>
              {rawGraph.focusedIncidentId
                ? `Subgraph for ${rawGraph.focusedIncidentId}`
                : "Recent non-heartbeat events (no incident open)"}
              {rawGraph.unresolvedEventIds.length > 0
                ? ` · ${rawGraph.unresolvedEventIds.length} unresolved ID(s)`
                : ""}
            </span>
          </div>
          <div className={styles.toolbarBtns}>
            <button
              type="button"
              className="vi-btn"
              onClick={() => {
                if (replaying) {
                  stopReplay();
                } else if (orderedNodes.length > 0) {
                  setSelectedNodeId(null);
                  setReplayStep(1);
                  setReplaying(true);
                }
              }}
            >
              {replaying ? <RotateCcw size={13} /> : <Play size={13} />}
              <span>{replaying ? "Stop replay" : "Replay the evidence"}</span>
            </button>
            <button type="button" className="vi-btn" onClick={() => setFitTrigger((v) => v + 1)}>
              <Maximize2 size={13} />
              <span>Fit to view</span>
            </button>
            <div className={styles.viewToggle} role="group" aria-label="View mode">
              <button
                type="button"
                className={`${styles.toggleBtn} ${viewMode === "graph" ? styles.toggleActive : ""}`}
                onClick={() => setViewMode("graph")}
              >
                <Network size={13} /> Graph
              </button>
              <button
                type="button"
                className={`${styles.toggleBtn} ${viewMode === "list" ? styles.toggleActive : ""}`}
                onClick={() => setViewMode("list")}
              >
                <List size={13} /> List
              </button>
            </div>
          </div>
        </div>
        {fetchError && (
          <div className={styles.pad}>
            <PanelState kind="error" title="Could not load incident evidence" detail={fetchError} />
          </div>
        )}
        <div className={styles.canvasArea}>
          {loading && rawGraph.nodes.length === 0 ? (
            <div className={styles.pad}>
              <PanelState kind="loading" title="Building evidence subgraph…" />
            </div>
          ) : viewMode === "list" ? (
            <OegListView
              graph={filteredGraph}
              selectedNodeId={selectedNodeId}
              onSelectNode={(n) => setSelectedNodeId(n.id)}
            />
          ) : (
            <Suspense fallback={<div className={styles.pad}><PanelState kind="loading" title="Loading graph canvas…" /></div>}>
              <LazyOegCanvas
                graph={filteredGraph}
                selectedNodeId={selectedNodeId}
                highlightedNodeIds={highlightedNodeIds}
                highlightedEdgeIds={highlightedEdgeIds}
                visibleNodeIds={visibleNodeIds}
                fitTrigger={fitTrigger}
                onSelectNode={handleSelectCanvasNode}
              />
            </Suspense>
          )}
        </div>
        <OegDetailPanel
          node={selectedNode}
          connectedCount={highlightedNodeIds.size}
          onClose={() => setSelectedNodeId(null)}
        />
      </div>
    </div>
  );
}
