import type {
  ExposureComparison,
  IncidentRecord,
  LineEvent,
  ProvenanceTag,
  UnitVisitRecord,
} from "../types/contracts";
import type { UnitTraceItem } from "./api";
import { formatPct } from "./format";

export type OegNodeType =
  | "machine"
  | "event"
  | "unit"
  | "inspection"
  | "incident"
  | "association"
  | "recommendation"
  | "decision";

export type OegEdgeType =
  | "emitted_by"
  | "cited_as_evidence"
  | "affects"
  | "visited"
  | "inspected"
  | "associated_with"
  | "recommends"
  | "decided";

export type OegLane = 0 | 1 | 2 | 3 | 4;

export interface OegNode {
  id: string;
  nodeType: OegNodeType;
  lane: OegLane;
  label: string;
  subtitle: string;
  ts: number | null;
  machineId: string | null;
  provenance?: ProvenanceTag;
  unresolved?: boolean;
  meta: Record<string, unknown>;
}

export interface OegEdge {
  id: string;
  source: string;
  target: string;
  edgeType: OegEdgeType;
  label: string;
  dashed: boolean;
  insufficientEvidence?: boolean;
}

export interface OegGraph {
  nodes: OegNode[];
  edges: OegEdge[];
  unresolvedEventIds: string[];
  focusedIncidentId: string | null;
}

export interface OegBuildInput {
  incidents: IncidentRecord[];
  selectedIncidentId?: string | null;
  selectedIncidentDetail?: IncidentRecord | null;
  events: LineEvent[];
  unitVisits?: UnitVisitRecord[];
  unitTraces?: UnitTraceItem[];
  exposureComparisons?: ExposureComparison[];
  machineIds?: string[];
}

export interface OegFilters {
  machineId?: string | null;
  nodeTypes?: OegNodeType[] | null;
  startTs?: number | null;
  endTs?: number | null;
  search?: string;
}

export function nodeLane(nodeType: OegNodeType): OegLane {
  switch (nodeType) {
    case "machine":
      return 0;
    case "event":
    case "unit":
    case "inspection":
      return 1;
    case "incident":
    case "association":
      return 2;
    case "recommendation":
      return 3;
    case "decision":
      return 4;
  }
}

function addNode(map: Map<string, OegNode>, node: OegNode): void {
  const existing = map.get(node.id);
  if (!existing) {
    map.set(node.id, node);
    return;
  }
  // Prefer resolved over unresolved node if event arrives later.
  if (existing.unresolved && !node.unresolved) {
    map.set(node.id, node);
  }
}

function addEdge(map: Map<string, OegEdge>, edge: OegEdge): void {
  if (!map.has(edge.id)) {
    map.set(edge.id, edge);
  }
}

function eventSubtitle(ev: LineEvent): string {
  switch (ev.type) {
    case "state_change":
      return `${ev.payload.from} → ${ev.payload.to}`;
    case "anomaly":
      return `${ev.payload.signal}: ${ev.payload.value.toFixed(2)} (base ${ev.payload.baseline.toFixed(2)})`;
    case "inspection":
      return `${ev.payload.unit_id ?? "unit"} · ${ev.payload.verdict.toUpperCase()}`;
    case "cycle_complete":
      return `${ev.payload.unit_id ?? "unit"} · ${(ev.payload.cycle_ms / 1000).toFixed(2)}s`;
    case "unit_started":
      return `unit ${ev.payload.unit_id ?? "—"}`;
    case "data_quality":
      return `${ev.payload.signal}: ${ev.payload.problem}`;
    case "heartbeat":
      return `${ev.payload.state} · outbox ${ev.payload.outbox_depth}`;
  }
}

function ensureMachineNode(nodes: Map<string, OegNode>, machineId: string): string {
  const id = `machine:${machineId}`;
  addNode(nodes, {
    id,
    nodeType: "machine",
    lane: 0,
    label: machineId,
    subtitle: "Serial station",
    ts: null,
    machineId,
    provenance: "observed",
    meta: { machine_id: machineId },
  });
  return id;
}

function ensureEventNode(
  nodes: Map<string, OegNode>,
  edges: Map<string, OegEdge>,
  eventById: Map<string, LineEvent>,
  unresolved: Set<string>,
  eventId: string,
  fallbackMachineId?: string | null
): string {
  const nodeId = `event:${eventId}`;
  const ev = eventById.get(eventId);
  if (ev) {
    addNode(nodes, {
      id: nodeId,
      nodeType: "event",
      lane: 1,
      label: ev.event_id,
      subtitle: `${ev.type} · ${eventSubtitle(ev)}`,
      ts: ev.ts,
      machineId: ev.machine_id,
      provenance: "observed",
      unresolved: false,
      meta: ev as unknown as Record<string, unknown>,
    });
    const mNodeId = ensureMachineNode(nodes, ev.machine_id);
    addEdge(edges, {
      id: `emitted_by:${mNodeId}->${nodeId}`,
      source: mNodeId,
      target: nodeId,
      edgeType: "emitted_by",
      label: "emitted by",
      dashed: false,
    });
  } else {
    unresolved.add(eventId);
    addNode(nodes, {
      id: nodeId,
      nodeType: "event",
      lane: 1,
      label: eventId,
      subtitle: "event not retained or not loaded",
      ts: null,
      machineId: fallbackMachineId ?? null,
      unresolved: true,
      meta: { event_id: eventId, reason: "event not retained or not loaded" },
    });
  }
  return nodeId;
}

function formatAssociationLabel(exp: ExposureComparison): string {
  const expRate =
    exp.exposed_total > 0 ? formatPct(exp.exposed_defect_rate, 0) : "—";
  const unexpRate =
    exp.unexposed_total > 0 ? formatPct(exp.unexposed_defect_rate, 0) : "—";
  const base = `exp ${expRate} (${exp.exposed_defects}/${exp.exposed_total}) vs unexp ${unexpRate} (${exp.unexposed_defects}/${exp.unexposed_total})`;
  return exp.insufficient_evidence ? `${base} · insufficient evidence` : base;
}

/**
 * Pure Operational Evidence Graph builder.
 * When `selectedIncidentId` is provided, only that incident's subgraph is returned
 * so the full raw event log is never dumped onto the canvas.
 */
export function buildEvidenceGraph(input: OegBuildInput): OegGraph {
  const nodes = new Map<string, OegNode>();
  const edges = new Map<string, OegEdge>();
  const unresolved = new Set<string>();

  const eventById = new Map<string, LineEvent>();
  for (const ev of input.events) {
    eventById.set(ev.event_id, ev);
  }

  // Gather active incident strictly when selected; otherwise fall back to first incident or bounded recent events.
  let focusedIncident: IncidentRecord | null = null;
  if (input.selectedIncidentId) {
    if (
      input.selectedIncidentDetail &&
      input.selectedIncidentDetail.incident_id === input.selectedIncidentId
    ) {
      focusedIncident = input.selectedIncidentDetail;
    } else {
      focusedIncident =
        input.incidents.find((i) => i.incident_id === input.selectedIncidentId) ?? null;
    }
  } else if (input.incidents.length > 0) {
    focusedIncident = input.incidents[0];
  }

  if (focusedIncident) {
    const inc = focusedIncident;
    const incNodeId = `incident:${inc.incident_id}`;
    const affectedMachineNodeId = ensureMachineNode(nodes, inc.affected_machine_id);

    addNode(nodes, {
      id: incNodeId,
      nodeType: "incident",
      lane: 2,
      label: inc.incident_id,
      subtitle: inc.title,
      ts: inc.opened_ts,
      machineId: inc.affected_machine_id,
      provenance: "inference",
      meta: inc as unknown as Record<string, unknown>,
    });

    addEdge(edges, {
      id: `affects:${affectedMachineNodeId}->${incNodeId}`,
      source: affectedMachineNodeId,
      target: incNodeId,
      edgeType: "affects",
      label: "affects",
      dashed: false,
    });

    const citedUnitIds = new Set<string>();

    for (const eid of inc.evidence_event_ids ?? []) {
      const evNodeId = ensureEventNode(nodes, edges, eventById, unresolved, eid, inc.affected_machine_id);
      addEdge(edges, {
        id: `cited:${evNodeId}->${incNodeId}`,
        source: evNodeId,
        target: incNodeId,
        edgeType: "cited_as_evidence",
        label: "cited as evidence",
        dashed: false,
      });

      const ev = eventById.get(eid);
      if (ev && (ev.type === "inspection" || ev.type === "cycle_complete" || ev.type === "unit_started")) {
        const uid = ev.payload.unit_id;
        if (uid) {
          citedUnitIds.add(uid);
          const uNodeId = `unit:${uid}`;
          addNode(nodes, {
            id: uNodeId,
            nodeType: "unit",
            lane: 1,
            label: uid,
            subtitle: `Referenced by ${ev.machine_id}`,
            ts: ev.ts,
            machineId: ev.machine_id,
            provenance: "observed",
            meta: { unit_id: uid },
          });
          const mNodeId = ensureMachineNode(nodes, ev.machine_id);
          addEdge(edges, {
            id: `visited:${mNodeId}->${uNodeId}`,
            source: mNodeId,
            target: uNodeId,
            edgeType: "visited",
            label: "visited",
            dashed: false,
          });
          if (ev.type === "inspection") {
            const inspNodeId = `inspection:${ev.event_id}`;
            addNode(nodes, {
              id: inspNodeId,
              nodeType: "inspection",
              lane: 1,
              label: `${ev.payload.verdict.toUpperCase()} · ${uid}`,
              subtitle: `Score ${ev.payload.score.toFixed(2)} at ${ev.machine_id}`,
              ts: ev.ts,
              machineId: ev.machine_id,
              provenance: "observed",
              meta: ev as unknown as Record<string, unknown>,
            });
            addEdge(edges, {
              id: `inspected:${uNodeId}->${inspNodeId}`,
              source: uNodeId,
              target: inspNodeId,
              edgeType: "inspected",
              label: "inspected",
              dashed: false,
            });
          }
        }
      }
    }

    // Also include unit visits / traces only for units already cited by the incident's evidence (capped to keep graph readable).
    const allVisits: UnitVisitRecord[] = [...(input.unitVisits ?? [])];
    for (const tr of input.unitTraces ?? []) {
      for (const v of tr.visits) {
        allVisits.push(v);
      }
    }
    const seenVisit = new Set<string>();
    for (const v of allVisits) {
      if (!citedUnitIds.has(v.unit_id)) continue;
      const visitKey = `${v.unit_id}:${v.machine_id}:${v.in_ts}`;
      if (seenVisit.has(visitKey)) continue;
      seenVisit.add(visitKey);
      const uNodeId = `unit:${v.unit_id}`;
      const mNodeId = ensureMachineNode(nodes, v.machine_id);
      addNode(nodes, {
        id: uNodeId,
        nodeType: "unit",
        lane: 1,
        label: v.unit_id,
        subtitle: v.inferred ? "FIFO-inferred visit" : "Observed unit",
        ts: v.in_ts,
        machineId: v.machine_id,
        provenance: v.inferred ? "inference" : "observed",
        meta: { unit_id: v.unit_id, inferred: Boolean(v.inferred) },
      });
      addEdge(edges, {
        id: `visited:${mNodeId}->${uNodeId}`,
        source: mNodeId,
        target: uNodeId,
        edgeType: "visited",
        label: v.inferred ? "visited (inferred)" : "visited",
        dashed: Boolean(v.inferred),
      });
      if (v.verdict) {
        const inspNodeId = `inspection:visit:${v.unit_id}:${v.machine_id}`;
        addNode(nodes, {
          id: inspNodeId,
          nodeType: "inspection",
          lane: 1,
          label: `${v.verdict.toUpperCase()} · ${v.unit_id}`,
          subtitle: `Verdict at ${v.machine_id}`,
          ts: v.out_ts ?? v.in_ts,
          machineId: v.machine_id,
          provenance: "observed",
          meta: v as unknown as Record<string, unknown>,
        });
        addEdge(edges, {
          id: `inspected:${uNodeId}->${inspNodeId}`,
          source: uNodeId,
          target: inspNodeId,
          edgeType: "inspected",
          label: "inspected",
          dashed: false,
        });
      }
    }

    // Merge incident exposure comparisons and live /compare-exposure results (dedup by upstream + signal).
    const exposures = new Map<string, ExposureComparison>();
    for (const exp of inc.exposure_comparisons ?? []) {
      exposures.set(`${exp.upstream_machine_id}:${exp.anomaly_signal}`, exp);
    }
    for (const exp of input.exposureComparisons ?? []) {
      exposures.set(`${exp.upstream_machine_id}:${exp.anomaly_signal}`, exp);
    }

    for (const [key, exp] of exposures.entries()) {
      const assocNodeId = `association:${inc.incident_id}:${key}`;
      const assocLabel = formatAssociationLabel(exp);
      const upMachineNodeId = ensureMachineNode(nodes, exp.upstream_machine_id);

      addNode(nodes, {
        id: assocNodeId,
        nodeType: "association",
        lane: 2,
        label: `${exp.upstream_machine_id} · ${exp.anomaly_signal}`,
        subtitle: exp.insufficient_evidence
          ? `Insufficient evidence · ${assocLabel}`
          : exp.association_summary,
        ts: inc.opened_ts,
        machineId: exp.upstream_machine_id,
        provenance: exp.provenance ?? "inference",
        meta: exp as unknown as Record<string, unknown>,
      });

      const supportingIds = exp.supporting_event_ids ?? [];
      if (supportingIds.length > 0) {
        for (const sid of supportingIds.slice(0, 6)) {
          const evNodeId = ensureEventNode(
            nodes,
            edges,
            eventById,
            unresolved,
            sid,
            exp.upstream_machine_id
          );
          addEdge(edges, {
            id: `assoc:${evNodeId}->${assocNodeId}`,
            source: evNodeId,
            target: assocNodeId,
            edgeType: "associated_with",
            label: assocLabel,
            dashed: true,
            insufficientEvidence: exp.insufficient_evidence,
          });
        }
      } else {
        addEdge(edges, {
          id: `assoc:${upMachineNodeId}->${assocNodeId}`,
          source: upMachineNodeId,
          target: assocNodeId,
          edgeType: "associated_with",
          label: assocLabel,
          dashed: true,
          insufficientEvidence: exp.insufficient_evidence,
        });
      }

      addEdge(edges, {
        id: `assoc:${assocNodeId}->${incNodeId}`,
        source: assocNodeId,
        target: incNodeId,
        edgeType: "associated_with",
        label: exp.insufficient_evidence ? "insufficient evidence" : "association",
        dashed: true,
        insufficientEvidence: exp.insufficient_evidence,
      });
    }

    for (const rec of inc.recommendations ?? []) {
      const recNodeId = `recommendation:${rec.recommendation_id}`;
      addNode(nodes, {
        id: recNodeId,
        nodeType: "recommendation",
        lane: 3,
        label: rec.recommendation_id,
        subtitle: rec.action,
        ts: inc.updated_ts,
        machineId: inc.affected_machine_id,
        provenance: rec.provenance ?? "recommendation",
        meta: rec as unknown as Record<string, unknown>,
      });
      addEdge(edges, {
        id: `recommends:${incNodeId}->${recNodeId}`,
        source: incNodeId,
        target: recNodeId,
        edgeType: "recommends",
        label: "recommends",
        dashed: false,
      });

      if (rec.latest_decision) {
        const dec = rec.latest_decision;
        const decNodeId = `decision:${dec.decision_id}`;
        addNode(nodes, {
          id: decNodeId,
          nodeType: "decision",
          lane: 4,
          label: dec.decision.toUpperCase(),
          subtitle: dec.note ? `${dec.decided_by}: ${dec.note}` : `Recorded by ${dec.decided_by}`,
          ts: dec.decided_at_ts,
          machineId: inc.affected_machine_id,
          provenance: "observed",
          meta: dec as unknown as Record<string, unknown>,
        });
        addEdge(edges, {
          id: `decided:${recNodeId}->${decNodeId}`,
          source: recNodeId,
          target: decNodeId,
          edgeType: "decided",
          label: "decided",
          dashed: false,
        });
      }
    }

    return {
      nodes: Array.from(nodes.values()),
      edges: Array.from(edges.values()),
      unresolvedEventIds: Array.from(unresolved.values()),
      focusedIncidentId: inc.incident_id,
    };
  }

  // No incidents exist yet: show the line machines and at most 20 non-heartbeat events.
  for (const mid of input.machineIds ?? []) {
    ensureMachineNode(nodes, mid);
  }
  const interesting = input.events
    .filter((ev) => ev.type !== "heartbeat")
    .slice(-20);
  for (const ev of interesting) {
    ensureEventNode(nodes, edges, eventById, unresolved, ev.event_id, ev.machine_id);
  }

  return {
    nodes: Array.from(nodes.values()),
    edges: Array.from(edges.values()),
    unresolvedEventIds: Array.from(unresolved.values()),
    focusedIncidentId: null,
  };
}

/**
 * Compute all upstream and downstream node/edge IDs reachable from `startNodeId`.
 */
export function computeConnectedPath(
  edges: OegEdge[],
  startNodeId: string | null
): { nodeIds: Set<string>; edgeIds: Set<string> } {
  const nodeIds = new Set<string>();
  const edgeIds = new Set<string>();
  if (!startNodeId) return { nodeIds, edgeIds };

  const incoming = new Map<string, OegEdge[]>();
  const outgoing = new Map<string, OegEdge[]>();
  for (const e of edges) {
    const outList = outgoing.get(e.source) ?? [];
    outList.push(e);
    outgoing.set(e.source, outList);

    const inList = incoming.get(e.target) ?? [];
    inList.push(e);
    incoming.set(e.target, inList);
  }

  nodeIds.add(startNodeId);

  const upQueue = [startNodeId];
  while (upQueue.length > 0) {
    const cur = upQueue.shift()!;
    for (const e of incoming.get(cur) ?? []) {
      edgeIds.add(e.id);
      if (!nodeIds.has(e.source)) {
        nodeIds.add(e.source);
        upQueue.push(e.source);
      }
    }
  }

  const downQueue = [startNodeId];
  while (downQueue.length > 0) {
    const cur = downQueue.shift()!;
    for (const e of outgoing.get(cur) ?? []) {
      edgeIds.add(e.id);
      if (!nodeIds.has(e.target)) {
        nodeIds.add(e.target);
        downQueue.push(e.target);
      }
    }
  }

  return { nodeIds, edgeIds };
}

export function filterEvidenceGraph(graph: OegGraph, filters: OegFilters): OegGraph {
  const searchNorm = filters.search?.trim().toLowerCase() ?? "";
  const allowedTypes =
    filters.nodeTypes && filters.nodeTypes.length > 0 ? new Set(filters.nodeTypes) : null;

  const keptNodes = graph.nodes.filter((n) => {
    if (allowedTypes && !allowedTypes.has(n.nodeType)) return false;
    if (filters.machineId && n.machineId !== filters.machineId) return false;
    if (filters.startTs !== null && filters.startTs !== undefined && n.ts !== null && n.ts < filters.startTs) {
      return false;
    }
    if (filters.endTs !== null && filters.endTs !== undefined && n.ts !== null && n.ts > filters.endTs) {
      return false;
    }
    if (searchNorm) {
      const hay = `${n.id} ${n.label} ${n.subtitle}`.toLowerCase();
      if (!hay.includes(searchNorm)) return false;
    }
    return true;
  });

  const keptIds = new Set(keptNodes.map((n) => n.id));
  const keptEdges = graph.edges.filter((e) => keptIds.has(e.source) && keptIds.has(e.target));

  return {
    ...graph,
    nodes: keptNodes,
    edges: keptEdges,
  };
}
