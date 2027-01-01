"""Plant simulator runner combining the shared DES engine, fault schedule, and telemetry."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from contracts import (
    FaultType,
    LineConfig,
    ScenarioConfig,
    load_line_config,
    load_scenario_config,
)

from .des import DEFAULT_START_TS_MS, DESResult, SerialLineDES
from .telemetry import GroundTruthFaultWindow, PlantTelemetrySample, TelemetryGenerator


@dataclass(frozen=True)
class PlantRunResult:
    """Complete deterministic output of running one scenario in the plant simulator."""

    scenario_id: str
    seed: int
    start_ts: int
    end_ts: int
    ticks: list[list[PlantTelemetrySample]]
    des_result: DESResult
    ground_truth_faults: list[GroundTruthFaultWindow]


class PlantSimulator:
    """Simulates a serial manufacturing line with injected faults and raw sensor ticks."""

    def __init__(
        self,
        line_config: LineConfig,
        scenario: ScenarioConfig,
        *,
        seed_override: int | None = None,
        start_ts: int = DEFAULT_START_TS_MS,
    ) -> None:
        self._line_config = line_config
        self._scenario = scenario
        self._seed = scenario.seed if seed_override is None else seed_override
        self._start_ts = start_ts
        self._end_ts = start_ts + scenario.duration_s * 1000

    @property
    def seed(self) -> int:
        return self._seed

    @property
    def start_ts(self) -> int:
        return self._start_ts

    @property
    def end_ts(self) -> int:
        return self._end_ts

    def ground_truth_fault_windows(self) -> list[GroundTruthFaultWindow]:
        """Return fault windows strictly for evaluator scoring (Rule 6)."""
        windows: list[GroundTruthFaultWindow] = []
        for fault in self._scenario.faults:
            f_start = self._start_ts + fault.start_offset_s * 1000
            f_end = f_start + fault.duration_s * 1000
            windows.append(
                GroundTruthFaultWindow(
                    fault_id=fault.fault_id,
                    fault_type=fault.fault_type,
                    machine_id=fault.machine_id,
                    signal=fault.signal,
                    start_ts=f_start,
                    end_ts=f_end,
                    causal_to_defect=fault.causal_to_defect,
                    description=fault.description,
                )
            )
        return windows

    def iter_ticks(self) -> Iterator[tuple[int, list[PlantTelemetrySample]]]:
        """Yield `(tick_ts, machine_samples)` deterministically every `scenario.tick_ms`."""
        des = SerialLineDES(
            self._line_config,
            start_ts=self._start_ts,
            seed=self._seed,
            faults=self._scenario.faults,
        )
        telemetry = TelemetryGenerator(
            self._line_config,
            start_ts=self._start_ts,
            seed=self._seed,
        )
        tick_ms = self._scenario.tick_ms
        cur_ts = self._start_ts
        while cur_ts <= self._end_ts:
            des.advance_to(cur_ts)
            new_cycles = des.drain_new_cycles()
            samples = telemetry.sample_tick(des, cur_ts, new_cycles)
            yield cur_ts, samples
            cur_ts += tick_ms

    def run(self) -> PlantRunResult:
        """Execute the full scenario and return deterministic ticks, DES traces, and truth."""
        des = SerialLineDES(
            self._line_config,
            start_ts=self._start_ts,
            seed=self._seed,
            faults=self._scenario.faults,
        )
        telemetry = TelemetryGenerator(
            self._line_config,
            start_ts=self._start_ts,
            seed=self._seed,
        )
        tick_ms = self._scenario.tick_ms
        ticks: list[list[PlantTelemetrySample]] = []

        cur_ts = self._start_ts
        while cur_ts <= self._end_ts:
            des.advance_to(cur_ts)
            new_cycles = des.drain_new_cycles()
            ticks.append(telemetry.sample_tick(des, cur_ts, new_cycles))
            cur_ts += tick_ms

        des_result = des.run(self._end_ts)
        return PlantRunResult(
            scenario_id=self._scenario.scenario_id,
            seed=self._seed,
            start_ts=self._start_ts,
            end_ts=self._end_ts,
            ticks=ticks,
            des_result=des_result,
            ground_truth_faults=self.ground_truth_fault_windows(),
        )

    def outage_windows(self) -> dict[str, list[tuple[int, int]]]:
        """Return core/llm offline windows for scenario orchestration and evaluation."""
        outages: dict[str, list[tuple[int, int]]] = {"core": [], "llm": []}
        for fault in self._scenario.faults:
            f_start = self._start_ts + fault.start_offset_s * 1000
            f_end = f_start + fault.duration_s * 1000
            if fault.fault_type == FaultType.CORE_OFFLINE:
                outages["core"].append((f_start, f_end))
            elif fault.fault_type == FaultType.LLM_OFFLINE:
                outages["llm"].append((f_start, f_end))
        return outages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Virtual-Indus plant simulator")
    parser.add_argument(
        "--scenario",
        type=Path,
        default=Path("scenarios/s0_healthy.yaml"),
        help="Path to scenario YAML file",
    )
    parser.add_argument(
        "--line-config",
        type=Path,
        default=None,
        help="Optional override path to line.yaml",
    )
    parser.add_argument("--seed", type=int, default=None, help="Optional seed override")
    args = parser.parse_args(argv)

    scenario = load_scenario_config(args.scenario)
    line_cfg_path = args.line_config or Path(scenario.line_config_path)
    line_cfg = load_line_config(line_cfg_path)

    sim = PlantSimulator(line_cfg, scenario, seed_override=args.seed)
    res = sim.run()
    summary = {
        "scenario_id": res.scenario_id,
        "seed": res.seed,
        "ticks": len(res.ticks),
        "total_units_out": res.des_result.total_units_out,
        "good_units_out": res.des_result.good_units_out,
        "throughput_per_hour": round(res.des_result.throughput_per_hour, 3),
        "final_buffer_levels": res.des_result.final_buffer_levels,
        "data_source": "simulated",
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
