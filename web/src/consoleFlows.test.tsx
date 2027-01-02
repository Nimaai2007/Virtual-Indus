import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { useTwinStore } from "./store/useTwinStore";
import type {
  BottleneckResponse,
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

describe("Navigation, Replay mode, and Ask 429 handling", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "#live-floor");
    useTwinStore.getState().resetForTests();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("syncs tabs to URL hash, activates REPLAY mode with as_of_ts, and handles Ask HTTP 429", async () => {
    vi.stubGlobal("WebSocket", FakeWebSocket);

    const baseState: LineStateResponse = {
      line_id: "1",
      as_of_ts: 1767225800000,
      total_events_applied: 50,
      data_source: "simulated",
      machines: [
        { machine_id: "M1", state: "PRODUCING", stale: false, data_quality_issues: [] },
        { machine_id: "M2", state: "STARVED", stale: false, data_quality_issues: [] },
      ],
      buffers: [
        { buffer_id: "B1", upstream_machine_id: "M1", downstream_machine_id: "M2", level: 2, capacity: 6, fill_ratio: 0.33 },
      ],
      clock_skew_alerts: [],
      provenance: "observed",
    };

    const baseMetrics: MetricsResponse = {
      as_of_ts: 1767225800000,
      provenance: "observed",
      rolling_5m: {
        window_name: "rolling_5m",
        window_start_ts: 1767225500000,
        window_end_ts: 1767225800000,
        good_units_out: 10,
        line_throughput_per_hour: 120,
        machines: [],
      },
      shift: {
        window_name: "shift",
        window_start_ts: 1767225200000,
        window_end_ts: 1767225800000,
        good_units_out: 20,
        line_throughput_per_hour: 120,
        machines: [],
      },
    };

    const baseBn: BottleneckResponse = {
      as_of_ts: 1767225800000,
      window_ms: 300000,
      reported_bottleneck_machine_id: null,
      status: "no_verdict",
      agreement: null,
      persistence_ms: 30000,
      method_a: { status: "no_verdict", reason: "no_active_time" },
      method_b: { status: "no_verdict", reason: "none" },
      provenance: "inference",
    };

    const requestedUrls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requestedUrls.push(url);
        if (url.includes("/state")) return new Response(JSON.stringify(baseState), { status: 200 });
        if (url.includes("/metrics")) return new Response(JSON.stringify(baseMetrics), { status: 200 });
        if (url.includes("/bottleneck")) return new Response(JSON.stringify(baseBn), { status: 200 });
        if (url.includes("/incidents")) return new Response(JSON.stringify({ incidents: [] }), { status: 200 });
        if (url.includes("/ask")) {
          return new Response("Rate limit exceeded", {
            status: 429,
            headers: { "Retry-After": "45" },
          });
        }
        return new Response(JSON.stringify([]), { status: 200 });
      })
    );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId("data-source-badge")).toHaveTextContent("Simulated data");
    });

    // Scrub timeline back into history -> enters REPLAY mode
    const slider = screen.getByLabelText("Replay timeline scrubber");
    fireEvent.change(slider, { target: { value: "1767225400000" } });
    fireEvent.mouseUp(slider);

    await waitFor(() => {
      expect(screen.getByText(/REPLAY MODE/)).toBeInTheDocument();
    });
    expect(requestedUrls.some((u) => u.includes("/state?as_of_ts=1767225400000"))).toBe(true);
    expect(requestedUrls.some((u) => u.includes("/metrics?as_of_ts=1767225400000"))).toBe(true);
    expect(requestedUrls.some((u) => u.includes("/bottleneck?as_of_ts=1767225400000"))).toBe(true);

    // Return to live
    fireEvent.click(screen.getAllByRole("button", { name: "Back to live" })[0]);
    await waitFor(() => {
      expect(screen.queryByText(/REPLAY MODE/)).not.toBeInTheDocument();
    });

    // Navigate tabs and check URL hash sync
    fireEvent.click(screen.getByTestId("nav-tab-what-if"));
    expect(window.location.hash).toBe("#what-if");
    expect(screen.getByRole("heading", { name: "What-if lab" })).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("nav-tab-unit-trace"));
    expect(window.location.hash).toBe("#unit-trace");
    expect(screen.getByRole("heading", { name: "Unit trace" })).toBeInTheDocument();

    // Ctrl+K opens Ask drawer; HTTP 429 is handled cleanly
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = await screen.findByPlaceholderText(
      "Ask a question about line state, bottleneck, or incidents..."
    );
    fireEvent.change(input, { target: { value: "Status?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    await waitFor(() => {
      expect(screen.getByText(/Rate limit reached \(10 requests per minute\)/)).toBeInTheDocument();
    });
  });
});
