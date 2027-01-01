"""Phase 9 tests for `eval/run.py` and generated evaluation results."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

from contracts import (
    DataSource,
    HeartbeatEvent,
    HeartbeatPayload,
    MachineState,
    load_line_config,
    load_scenario_config,
)
from eval.run import (
    EvaluationReport,
    _compute_sim_ground_truth_bottleneck,
    _RawEventsBaselineRunner,
    _summarize_latencies,
    render_results_markdown,
    run_evaluation,
)
from eval.run import main as eval_main
from reasoner import LLMResponse

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"
SCENARIOS_DIR = ROOT_DIR / "scenarios"
DOCS_RESULTS = ROOT_DIR / "docs" / "results.md"


class _RootCauseProvider:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_s: float,
    ) -> LLMResponse:
        del tools, timeout_s
        self.messages = messages
        return LLMResponse(content="M2")


def test_raw_event_baseline_uses_the_configured_llm() -> None:
    provider = _RootCauseProvider()
    baseline = _RawEventsBaselineRunner(provider)

    prediction = asyncio.run(
        baseline.predict_root_cause(
            question="Identify the machine associated with the defect.",
            events=[
                HeartbeatEvent(
                    machine_id="M2",
                    boot_id="test",
                    seq=1,
                    ts=1,
                    data_source=DataSource.SIMULATED,
                    detector_version="test",
                    payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
                )
            ],
        )
    )

    assert prediction == "M2"
    assert provider.messages
    assert "Raw events" in str(provider.messages[-1]["content"])


def test_latency_summary_and_sim_ground_truth_bottleneck() -> None:
    empty = _summarize_latencies([])
    assert empty.count == 0
    assert empty.max_ms == 0.0

    stats = _summarize_latencies([10.0, 20.0, 30.0, 40.0])
    assert stats.count == 4
    assert stats.mean_ms == 25.0
    assert stats.max_ms == 40.0

    line_cfg = load_line_config(LINE_YAML)
    s0 = load_scenario_config(SCENARIOS_DIR / "s0_healthy.yaml")
    gt1, deltas1 = _compute_sim_ground_truth_bottleneck(line_cfg, s0, replications=3)
    gt2, deltas2 = _compute_sim_ground_truth_bottleneck(line_cfg, s0, replications=3)
    assert gt1 == "M3"
    assert gt1 == gt2
    assert deltas1 == deltas2
    assert deltas1["M3"] > 0.0


def test_render_results_markdown_preserves_report_values() -> None:
    report = EvaluationReport(
        generated_at_utc="2027-01-01 00:00:00 UTC",
        data_source="simulated",
        llm_mode="test model",
        anomaly_precision=0.95,
        anomaly_recall=1.0,
        anomaly_detection_delay_mean_ms=1500.0,
        anomaly_detection_delay_max_ms=3200.0,
        inspection_precision=1.0,
        inspection_recall=1.0,
        bottleneck_accuracy=0.875,
        root_cause_top1_twin=1.0,
        root_cause_top1_baseline=0.7143,
        insufficient_evidence_rate=0.25,
        latencies_ms={"edge_detection": _summarize_latencies([1.0, 3.0])},
        scenario_rows=[
            {
                "scenario_id": "S0",
                "seed": 100,
                "events": 2015,
                "anomalies": 0,
                "incidents": 0,
                "downstream_incidents": 0,
                "inconsistent_buffers": 0,
                "good_units_out": 73,
                "throughput_per_hour": 876.0,
            }
        ],
        bottleneck_rows=[
            {
                "scenario_id": "S0",
                "seed": 100,
                "at_ts": 1767225600000,
                "ground_truth": "M3",
                "twin_reported": "M3",
                "method_a": "M3",
                "method_b": "M3",
                "match": True,
            }
        ],
        root_cause_rows=[
            {
                "scenario_id": "S2",
                "seed": 102,
                "ground_truth": "M2",
                "twin_prediction": "M2",
                "baseline_prediction": "M2",
                "twin_correct": True,
                "baseline_correct": True,
            }
        ],
    )
    md = render_results_markdown(report)
    assert "# Evaluation Results (Simulated Data)" in md
    assert "**Data source:** `simulated`" in md
    assert "| Anomaly Precision (window-level) | 0.9500 |" in md
    assert "| S0 | 100 | 2015 | 0 | 0 | 0 | 0 | 73 | 876.0 |" in md


def test_results_do_not_present_scripted_validator_mix_as_llm_performance() -> None:
    report = EvaluationReport(
        generated_at_utc="2027-01-01 00:00:00 UTC",
        data_source="simulated",
        llm_mode="not run",
        anomaly_precision=0.0,
        anomaly_recall=0.0,
        anomaly_detection_delay_mean_ms=0.0,
        anomaly_detection_delay_max_ms=0.0,
        inspection_precision=0.0,
        inspection_recall=0.0,
        bottleneck_accuracy=0.0,
        root_cause_top1_twin=0.0,
        root_cause_top1_baseline=None,
        insufficient_evidence_rate=0.0,
        latencies_ms={},
        scenario_rows=[],
        bottleneck_rows=[],
        root_cause_rows=[],
    )

    md = render_results_markdown(report)

    assert "not run" in md
    assert "Rejected Numbers per 100 LLM Answers" not in md
    assert "Rejected Event IDs per 100 LLM Answers" not in md


def test_run_evaluation_end_to_end_subset_and_docs_present(
    tmp_path: Path, mosquitto_broker: tuple[str, int]
) -> None:
    sub_scenarios = tmp_path / "scenarios"
    sub_scenarios.mkdir()
    for fname in ("s0_healthy.yaml", "s2_m2_pressure_defect.yaml"):
        shutil.copy2(SCENARIOS_DIR / fname, sub_scenarios / fname)

    out_md = tmp_path / "results.md"
    report = run_evaluation(
        line_config_path=LINE_YAML,
        scenarios_dir=sub_scenarios,
        output_md_path=out_md,
        use_live_llm=False,
        mqtt_host=mosquitto_broker[0],
        mqtt_port=mosquitto_broker[1],
    )

    assert report.data_source == "simulated"
    assert "not run" in report.llm_mode
    assert report.latencies_ms["reasoner"].count == 0
    assert report.root_cause_top1_baseline is None
    assert len(report.bottleneck_rows) == len(report.scenario_rows) * 4

    s0_row = next(r for r in report.scenario_rows if r["scenario_id"] == "S0")
    assert s0_row["anomalies"] == 0
    assert s0_row["incidents"] == 0

    assert out_md.exists()
    content = out_md.read_text(encoding="utf-8")
    assert "Evaluation Results (Simulated Data)" in content
    assert "Same LLM, Raw Events" in content
    assert "| S2 |" in content

    # Verify committed docs/results.md generated by `python -m eval.run`.
    assert DOCS_RESULTS.exists()
    docs_text = DOCS_RESULTS.read_text(encoding="utf-8")
    assert "Evaluation Results (Simulated Data)" in docs_text
    assert "| S7 |" in docs_text


def test_run_evaluation_repeats_each_scenario_across_seeds(
    tmp_path: Path, mosquitto_broker: tuple[str, int]
) -> None:
    sub_scenarios = tmp_path / "scenarios"
    sub_scenarios.mkdir()
    shutil.copy2(SCENARIOS_DIR / "s0_healthy.yaml", sub_scenarios / "s0_healthy.yaml")

    report = run_evaluation(
        line_config_path=LINE_YAML,
        scenarios_dir=sub_scenarios,
        output_md_path=None,
        use_live_llm=False,
        seed_count=2,
        mqtt_host=mosquitto_broker[0],
        mqtt_port=mosquitto_broker[1],
    )

    assert len(report.scenario_rows) == 2
    assert len({row["seed"] for row in report.scenario_rows}) == 2


def test_evaluation_cli_formats_unavailable_llm_baseline(tmp_path: Path) -> None:
    scenarios_dir = tmp_path / "empty-scenarios"
    scenarios_dir.mkdir()

    assert (
        eval_main(
            [
                "--scenarios-dir",
                str(scenarios_dir),
                "--output",
                str(tmp_path / "results.md"),
            ]
        )
        == 0
    )


def test_evaluation_routes_events_through_mqtt_and_recovers_core_outage(
    tmp_path: Path, mosquitto_broker: tuple[str, int]
) -> None:
    sub_scenarios = tmp_path / "scenarios"
    sub_scenarios.mkdir()
    shutil.copy2(SCENARIOS_DIR / "s7_core_then_llm_offline.yaml", sub_scenarios)

    report = run_evaluation(
        line_config_path=LINE_YAML,
        scenarios_dir=sub_scenarios,
        output_md_path=None,
        use_live_llm=False,
        seed_count=1,
        mqtt_host=mosquitto_broker[0],
        mqtt_port=mosquitto_broker[1],
    )

    row = report.scenario_rows[0]
    assert row["core_outage_events"] > 0
    assert row["core_events"] == row["events"]
    assert report.latencies_ms["core_apply"].count >= row["core_events"]


def test_real_broker_s4_exposes_one_jam_and_consistent_buffers(
    tmp_path: Path, mosquitto_broker: tuple[str, int]
) -> None:
    sub_scenarios = tmp_path / "scenarios"
    sub_scenarios.mkdir()
    shutil.copy2(SCENARIOS_DIR / "s4_m5_jam_blocking.yaml", sub_scenarios)

    report = run_evaluation(
        line_config_path=LINE_YAML,
        scenarios_dir=sub_scenarios,
        output_md_path=None,
        use_live_llm=False,
        seed_count=3,
        mqtt_host=mosquitto_broker[0],
        mqtt_port=mosquitto_broker[1],
    )

    assert all(row["downstream_incidents"] == 1 for row in report.scenario_rows)
    assert all(row["inconsistent_buffers"] == 0 for row in report.scenario_rows), [
        (row["seed"], row["inconsistent_buffers"]) for row in report.scenario_rows
    ]
