import { describe, expect, it } from "vitest";
import {
  buildEvidenceGraph,
  computeConnectedPath,
  filterEvidenceGraph,
} from "./buildEvidenceGraph";
import type { IncidentRecord, LineEvent } from "../types/contracts";

const SAMPLE_EVENTS: LineEvent[] = [
  {
    boot_id: "b2",
    data_source: "simulated",
    detector_version: "edge-v2.0.0",
    event_id: "M2:b2:10",
    machine_id: "M2",
    payload: {
      baseline: 55.0,
      kind: "threshold_high",
      signal: "motor_temp_c",
      threshold: 75.0,
      value: 81.2,
    },
    schema_version: "2.0.0",
    seq: 10,
    ts: 1767225600000,
    type: "anomaly",
  },
  {
    boot_id: "b4",
    data_source: "simulated",
    detector_version: "edge-v2.0.0",
    event_id: "M4:b4:20",
    machine_id: "M4",
    payload: {
      score: 0.92,
      unit_id: "U-7",
      verdict: "defect",
    },
    schema_version: "2.0.0",
    seq: 20,
    ts: 1767225620000,
    type: "inspection",
  },
  {
    boot_id: "b1",
    data_source: "simulated",
    detector_version: "edge-v2.0.0",
    event_id: "M1:b1:99",
    machine_id: "M1",
    payload: { outbox_depth: 0, state: "PRODUCING" },
    schema_version: "2.0.0",
    seq: 99,
    ts: 1767225630000,
    type: "heartbeat",
  },
];

const SAMPLE_INCIDENT: IncidentRecord = {
  incident_id: "INC-42",
  affected_machine_id: "M4",
  trigger: "defect_rate_exceeded",
  status: "open",
  opened_ts: 1767225650000,
  updated_ts: 1767225660000,
  title: "M4 defect spike",
  summary: "Defect rate exceeded threshold.",
  evidence_event_ids: ["M2:b2:10", "M4:b4:20", "M4:missing:999"],
  exposure_comparisons: [
    {
      upstream_machine_id: "M2",
      anomaly_signal: "motor_temp_c",
      anomaly_kind: "threshold_high",
      association_summary: "Insufficient evidence for M2 motor_temp_c association.",
      exposed_defects: 5,
      exposed_total: 8,
      exposed_defect_rate: 0.625,
      unexposed_defects: 1,
      unexposed_total: 10,
      unexposed_defect_rate: 0.1,
      insufficient_evidence: true,
      supporting_event_ids: ["M2:b2:10"],
      provenance: "inference",
    },
  ],
  recommendations: [
    {
      recommendation_id: "REC-42",
      incident_id: "INC-42",
      action: "Inspect M2 cooling fan",
      priority: "high",
      provenance: "recommendation",
      latest_decision: {
        decision_id: "DEC-42",
        recommendation_id: "REC-42",
        incident_id: "INC-42",
        decision: "approve",
        note: "Checking fan belt",
        decided_by: "operator",
        decided_at_ts: 1767225670000,
      },
    },
  ],
  llm_status: "offline",
};

describe("buildEvidenceGraph", () => {
  it("builds focused incident subgraph across all 8 node types without dumping raw heartbeats", () => {
    const graph = buildEvidenceGraph({
      incidents: [SAMPLE_INCIDENT],
      selectedIncidentId: "INC-42",
      events: SAMPLE_EVENTS,
      unitVisits: [
        {
          unit_id: "U-7",
          machine_id: "M2",
          in_ts: 1767225590000,
          out_ts: 1767225605000,
          inferred: true,
        },
      ],
    });

    const types = new Set(graph.nodes.map((n) => n.nodeType));
    expect(types).toContain("machine");
    expect(types).toContain("event");
    expect(types).toContain("unit");
    expect(types).toContain("inspection");
    expect(types).toContain("incident");
    expect(types).toContain("association");
    expect(types).toContain("recommendation");
    expect(types).toContain("decision");

    // Raw heartbeat event is excluded from focused incident subgraph.
    expect(graph.nodes.some((n) => n.id === "event:M1:b1:99")).toBe(false);

    // Unresolved event IDs are explicitly flagged and never fabricated.
    expect(graph.unresolvedEventIds).toContain("M4:missing:999");
    const missingNode = graph.nodes.find((n) => n.id === "event:M4:missing:999");
    expect(missingNode?.unresolved).toBe(true);
    expect(missingNode?.subtitle).toBe("event not retained or not loaded");

    // Associations are dashed and carry insufficient evidence wording + rates/samples.
    const assocEdge = graph.edges.find(
      (e) => e.edgeType === "associated_with" && e.source === "event:M2:b2:10"
    );
    expect(assocEdge?.dashed).toBe(true);
    expect(assocEdge?.insufficientEvidence).toBe(true);
    expect(assocEdge?.label).toContain("insufficient evidence");
    expect(assocEdge?.label).toContain("5/8");
    expect(assocEdge?.label).toContain("1/10");

    // Decision links cleanly downstream of recommendation.
    expect(
      graph.edges.some(
        (e) =>
          e.edgeType === "decided" &&
          e.source === "recommendation:REC-42" &&
          e.target === "decision:DEC-42"
      )
    ).toBe(true);
  });

  it("computes connected upstream/downstream paths and filters by machine, type, and search", () => {
    const graph = buildEvidenceGraph({
      incidents: [SAMPLE_INCIDENT],
      selectedIncidentId: "INC-42",
      events: SAMPLE_EVENTS,
    });

    const path = computeConnectedPath(graph.edges, "incident:INC-42");
    expect(path.nodeIds.has("event:M2:b2:10")).toBe(true);
    expect(path.nodeIds.has("recommendation:REC-42")).toBe(true);
    expect(path.nodeIds.has("decision:DEC-42")).toBe(true);

    const byMachine = filterEvidenceGraph(graph, { machineId: "M2" });
    expect(byMachine.nodes.every((n) => n.machineId === "M2")).toBe(true);

    const bySearch = filterEvidenceGraph(graph, { search: "missing" });
    expect(bySearch.nodes.map((n) => n.id)).toEqual(["event:M4:missing:999"]);
  });

  it("caps fallback events to non-heartbeats when no incident exists", () => {
    const graph = buildEvidenceGraph({
      incidents: [],
      events: SAMPLE_EVENTS,
      machineIds: ["M1", "M2"],
    });
    expect(graph.focusedIncidentId).toBeNull();
    expect(graph.nodes.some((n) => n.id === "event:M1:b1:99")).toBe(false);
    expect(graph.nodes.some((n) => n.id === "event:M2:b2:10")).toBe(true);
  });
});
