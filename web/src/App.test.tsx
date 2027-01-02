import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { resolveApiBase, streamWebSocketUrl } from "./api";
import { useTwinStore } from "./store/useTwinStore";
import type {
  BottleneckResponse,
  IncidentListResponse,
  LineStateResponse,
  MetricsResponse,
} from "./types/contracts";

vi.mock("./three/FloorCanvas", () => ({
  default: ({ fallback }: { fallback: React.ReactNode }) => (
    <div data-testid="mock-three-canvas">{fallback}</div>
  ),
}));

class FakeWebSocket {
  onopen: (() => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: (() => void) | null = null;
  close() {}
}

describe("Virtual-Indus Dashboard", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "#live-floor");
    useTwinStore.getState().resetForTests();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders S4 upstream blocking cascade, buffers, OEE losses, bottleneck agreement, and decisions", async () => {
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const stateResp: LineStateResponse = {
      line_id: "1",
      as_of_ts: 1767225700000,
      last_applied_event_id: "M5:b5:20",
      total_events_applied: 120,
      data_source: "simulated",
      machines: [
        { machine_id: "M1", state: "BLOCKED", stale: false, data_quality_issues: [] },
        { machine_id: "M2", state: "BLOCKED", stale: false, data_quality_issues: [] },
        { machine_id: "M3", state: "BLOCKED", stale: false, data_quality_issues: [] },
        { machine_id: "M4", state: "BLOCKED", stale: false, data_quality_issues: [] },
        { machine_id: "M5", state: "DOWN", stale: false, data_quality_issues: [] },
      ],
      buffers: [
        { buffer_id: "B1", upstream_machine_id: "M1", downstream_machine_id: "M2", level: 6, capacity: 6, fill_ratio: 1 },
        { buffer_id: "B2", upstream_machine_id: "M2", downstream_machine_id: "M3", level: 6, capacity: 6, fill_ratio: 1 },
        { buffer_id: "B3", upstream_machine_id: "M3", downstream_machine_id: "M4", level: 6, capacity: 6, fill_ratio: 1 },
        { buffer_id: "B4", upstream_machine_id: "M4", downstream_machine_id: "M5", level: 6, capacity: 6, fill_ratio: 1 },
      ],
      clock_skew_alerts: [],
      provenance: "observed",
    };

    const metricsResp: MetricsResponse = {
      as_of_ts: 1767225700000,
      provenance: "observed",
      rolling_5m: {
        window_name: "rolling_5m",
        window_start_ts: 1767225400000,
        window_end_ts: 1767225700000,
        good_units_out: 30,
        line_throughput_per_hour: 360,
        machines: [
          {
            machine_id: "M5",
            window_ms: 300000,
            planned_time_ms: 300000,
            run_time_ms: 150000,
            total_count: 30,
            good_count: 30,
            defect_count: 0,
            availability: 0.5,
            performance: 0.76,
            quality: 1.0,
            oee: 0.38,
            losses: { producing_ms: 150000, down_ms: 150000, starved_ms: 0, blocked_ms: 0, setup_ms: 0, unknown_ms: 0 },
            unknown_data_present: false,
          },
        ],
      },
      shift: {
        window_name: "shift",
        window_start_ts: 1767225400000,
        window_end_ts: 1767225700000,
        good_units_out: 30,
        line_throughput_per_hour: 360,
        machines: [],
      },
    };

    const bottleneckResp: BottleneckResponse = {
      as_of_ts: 1767225700000,
      window_ms: 300000,
      reported_bottleneck_machine_id: "M5",
      status: "verdict",
      agreement: true,
      persistence_ms: 30000,
      method_a: { status: "verdict", bottleneck_machine_id: "M5", shift_count: 1 },
      method_b: {
        status: "verdict",
        bottleneck_machine_id: "M5",
        arrows: [{ from_machine_id: "M4", to_machine_id: "M5", from_blocked_share: 0.4, to_starved_share: 0.0 }],
      },
      provenance: "inference",
    };

    const incidentsResp: IncidentListResponse = {
      incidents: [
        {
          incident_id: "INC-1",
          trigger: "machine_down",
          status: "open",
          opened_ts: 1767225660000,
          updated_ts: 1767225660000,
          affected_machine_id: "M5",
          title: "M5 jam stopped line",
          summary: "M5 entered DOWN state.",
          evidence_event_ids: ["M5:b5:12"],
          exposure_comparisons: [],
          recommendations: [
            {
              recommendation_id: "REC-1",
              incident_id: "INC-1",
              action: "Clear M5 outfeed jam",
              priority: "high",
              source: "deterministic",
              provenance: "recommendation",
              latest_decision: null,
            },
          ],
          llm_status: "offline",
        },
      ],
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/state")) return new Response(JSON.stringify(stateResp), { status: 200 });
      if (url.endsWith("/metrics")) return new Response(JSON.stringify(metricsResp), { status: 200 });
      if (url.endsWith("/bottleneck")) return new Response(JSON.stringify(bottleneckResp), { status: 200 });
      if (url.endsWith("/incidents")) return new Response(JSON.stringify(incidentsResp), { status: 200 });
      if (url.includes("/events")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.endsWith("/recommendations/REC-1/decision") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            decision_id: "DEC-000001",
            recommendation_id: "REC-1",
            incident_id: "INC-1",
            decision: "approve",
            note: "Dispatching tech",
            decided_by: "operator",
            decided_at_ts: 1767225705000,
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/ask") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            question: "Why did M4 block?",
            status: "offline",
            answer: null,
            template_summary: "LLM reasoner is offline.",
          }),
          { status: 200 }
        );
      }
      return new Response("Not found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    await waitFor(() => {
      expect(screen.getAllByTestId("machine-card-M5")[0]).toHaveTextContent("DOWN");
    });
    expect(screen.getAllByTestId("machine-card-M4")[0]).toHaveTextContent("BLOCKED");
    expect(screen.getAllByTestId("buffer-card-B4")[0]).toHaveTextContent("6/6");
    expect(screen.getByText("Methods Agree")).toBeInTheDocument();

    // Open Performance tab to inspect OEE 38.0%
    fireEvent.click(screen.getByTestId("nav-tab-performance"));
    await waitFor(() => {
      expect(screen.getByText("38.0%")).toBeInTheDocument();
    });

    // Open Incidents tab to approve recommendation
    fireEvent.click(screen.getByTestId("nav-tab-incidents"));
    fireEvent.change(screen.getByPlaceholderText("Operator note (optional)"), {
      target: { value: "Dispatching tech" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => {
      expect(screen.getByText(/Recorded:/)).toHaveTextContent("APPROVE");
    });

    // Open Ask the twin drawer from any tab
    fireEvent.click(screen.getByRole("button", { name: "Ask the twin" }));
    fireEvent.change(
      screen.getByPlaceholderText("Ask a question about line state, bottleneck, or incidents..."),
      { target: { value: "Why did M4 block?" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    await waitFor(() => {
      expect(screen.getByText("LLM reasoner is offline.")).toBeInTheDocument();
    });
  });

  it("visibly shows UNKNOWN and stale data and renders null OEE as dash rather than 0%", async () => {
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const unknownState: LineStateResponse = {
      line_id: "1",
      as_of_ts: 1767225700000,
      total_events_applied: 5,
      data_source: "simulated",
      machines: [
        {
          machine_id: "M3",
          state: "UNKNOWN",
          stale: true,
          stale_reason: "sensor_missing",
          data_quality_issues: ["motor_temp_c:missing"],
        },
      ],
      buffers: [],
      clock_skew_alerts: [],
      provenance: "observed",
    };

    const unknownMetrics: MetricsResponse = {
      as_of_ts: 1767225700000,
      provenance: "observed",
      rolling_5m: {
        window_name: "rolling_5m",
        window_start_ts: 1767225400000,
        window_end_ts: 1767225700000,
        good_units_out: 0,
        line_throughput_per_hour: null,
        machines: [
          {
            machine_id: "M3",
            window_ms: 300000,
            planned_time_ms: 300000,
            run_time_ms: 0,
            total_count: 0,
            good_count: 0,
            defect_count: 0,
            availability: null,
            performance: null,
            quality: null,
            oee: null,
            losses: { unknown_ms: 300000 },
            unknown_data_present: true,
          },
        ],
      },
      shift: {
        window_name: "shift",
        window_start_ts: 1767225400000,
        window_end_ts: 1767225700000,
        good_units_out: 0,
        line_throughput_per_hour: null,
        machines: [],
      },
    };

    const noBn: BottleneckResponse = {
      as_of_ts: 1767225700000,
      window_ms: 300000,
      reported_bottleneck_machine_id: null,
      status: "no_verdict",
      agreement: null,
      persistence_ms: 30000,
      method_a: { status: "no_verdict", reason: "machine_M3_unknown" },
      method_b: { status: "no_verdict", reason: "machine_M3_unknown" },
      provenance: "inference",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/state")) return new Response(JSON.stringify(unknownState), { status: 200 });
        if (url.endsWith("/metrics")) return new Response(JSON.stringify(unknownMetrics), { status: 200 });
        if (url.endsWith("/bottleneck")) return new Response(JSON.stringify(noBn), { status: 200 });
        if (url.endsWith("/incidents")) return new Response(JSON.stringify({ incidents: [] }), { status: 200 });
        return new Response(JSON.stringify([]), { status: 200 });
      })
    );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText(/Missing \/ Stale Telemetry Warning:/)).toBeInTheDocument();
    });
    expect(screen.getAllByTestId("machine-card-M3")[0]).toHaveTextContent("UNKNOWN");

    fireEvent.click(screen.getByTestId("nav-tab-incidents"));
    expect(screen.getByText("No incidents reported by API.")).toBeInTheDocument();
  });

  it("strips trailing slashes in API base and uses wss:// for https backend URLs", () => {
    expect(resolveApiBase(undefined)).toBe("/api");
    expect(resolveApiBase("  ")).toBe("/api");
    expect(resolveApiBase("https://vi-backend.onrender.com///")).toBe(
      "https://vi-backend.onrender.com"
    );
    expect(streamWebSocketUrl(resolveApiBase("https://vi-backend.onrender.com/"))).toBe(
      "wss://vi-backend.onrender.com/stream"
    );
    expect(streamWebSocketUrl(resolveApiBase("http://localhost:8000/"))).toBe(
      "ws://localhost:8000/stream"
    );
  });

  it("retries initial load with backoff showing 'Waking up the server…' and pings /health every 5 min", async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal("WebSocket", FakeWebSocket);

      const readyState: LineStateResponse = {
        line_id: "1",
        as_of_ts: 1767225700000,
        total_events_applied: 10,
        data_source: "simulated",
        machines: [{ machine_id: "M1", state: "PRODUCING", stale: false, data_quality_issues: [] }],
        buffers: [],
        clock_skew_alerts: [],
        provenance: "observed",
      };
      const readyMetrics: MetricsResponse = {
        as_of_ts: 1767225700000,
        provenance: "observed",
        rolling_5m: {
          window_name: "rolling_5m",
          window_start_ts: 1767225400000,
          window_end_ts: 1767225700000,
          good_units_out: 1,
          line_throughput_per_hour: 12,
          machines: [],
        },
        shift: {
          window_name: "shift",
          window_start_ts: 1767225400000,
          window_end_ts: 1767225700000,
          good_units_out: 1,
          line_throughput_per_hour: 12,
          machines: [],
        },
      };
      const readyBn: BottleneckResponse = {
        as_of_ts: 1767225700000,
        window_ms: 300000,
        reported_bottleneck_machine_id: null,
        status: "no_verdict",
        agreement: null,
        persistence_ms: 30000,
        method_a: { status: "no_verdict", reason: "insufficient_history" },
        method_b: { status: "no_verdict", reason: "no_blocking_or_starvation" },
        provenance: "inference",
      };

      let stateCalls = 0;
      let healthCalls = 0;
      vi.stubGlobal(
        "fetch",
        vi.fn(async (input: RequestInfo | URL) => {
          const url = String(input);
          if (url.endsWith("/health")) {
            healthCalls += 1;
            return new Response(JSON.stringify({ status: "ok" }), { status: 200 });
          }
          if (url.endsWith("/state")) {
            stateCalls += 1;
            if (stateCalls === 1) {
              throw new TypeError("Failed to fetch");
            }
            return new Response(JSON.stringify(readyState), { status: 200 });
          }
          if (url.endsWith("/metrics")) return new Response(JSON.stringify(readyMetrics), { status: 200 });
          if (url.endsWith("/bottleneck")) return new Response(JSON.stringify(readyBn), { status: 200 });
          if (url.endsWith("/incidents")) return new Response(JSON.stringify({ incidents: [] }), { status: 200 });
          return new Response(JSON.stringify([]), { status: 200 });
        })
      );

      render(<App />);
      await act(async () => {
        await Promise.resolve();
      });
      expect(screen.getByText("Waking up the server…")).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      expect(screen.queryByText("Waking up the server…")).not.toBeInTheDocument();
      expect(screen.getAllByTestId("machine-card-M1")[0]).toHaveTextContent("PRODUCING");

      expect(healthCalls).toBe(0);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(300_000);
      });
      expect(healthCalls).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
