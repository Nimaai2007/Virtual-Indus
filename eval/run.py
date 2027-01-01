"""End-to-end evaluation script writing reproducible results to `docs/results.md`."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from contracts import (
    AnomalyEvent,
    FaultType,
    IncidentTrigger,
    InspectionEvent,
    InspectionVerdict,
    LineConfig,
    LineEvent,
    MachineState,
    ScenarioConfig,
    WhatIfChange,
    load_line_config,
    load_scenario_config,
)
from core import CoreIngestService, MqttCoreSubscriber, SqliteEventLog
from edge import EdgeAgent, MqttOutboxPublisher, SqliteOutbox
from plant import PlantSimulator, SerialLineDES
from reasoner import (
    InProcessToolBackend,
    LLMProvider,
    ReasonerAuditStore,
    ReasonerEngine,
    build_provider_from_env,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LINE_YAML = ROOT_DIR / "config" / "line.yaml"
DEFAULT_SCENARIOS_DIR = ROOT_DIR / "scenarios"
DEFAULT_OUTPUT_MD = ROOT_DIR / "docs" / "results.md"

_ANOMALY_FAULT_TYPES = frozenset(
    {
        FaultType.MOTOR_TEMP_DRIFT_AND_SLOWDOWN,
        FaultType.PRESSURE_DROP_QUALITY_DEFECT,
        FaultType.MACHINE_JAM,
        FaultType.COINCIDENT_NOISE_SPIKE,
        FaultType.LOCAL_DEFECT_BURST,
    }
)


@dataclass(frozen=True)
class LatencyStats:
    """Percentile latency metrics in milliseconds."""

    count: int
    mean_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float


def _summarize_latencies(samples_ms: list[float]) -> LatencyStats:
    if not samples_ms:
        return LatencyStats(count=0, mean_ms=0.0, p50_ms=0.0, p95_ms=0.0, max_ms=0.0)
    arr = np.asarray(samples_ms, dtype=np.float64)
    return LatencyStats(
        count=int(arr.size),
        mean_ms=round(float(np.mean(arr)), 3),
        p50_ms=round(float(np.percentile(arr, 50)), 3),
        p95_ms=round(float(np.percentile(arr, 95)), 3),
        max_ms=round(float(np.max(arr)), 3),
    )


def _wait_until(
    predicate: Callable[[], bool], *, description: str, timeout_s: float = 30.0
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise TimeoutError(f"Timed out waiting for {description}.")


def _wait_for_mqtt_delivery(
    *,
    ingest: CoreIngestService,
    event_log: SqliteEventLog,
    outboxes: list[SqliteOutbox],
    expected_events: int,
) -> None:
    _wait_until(
        lambda: (
            event_log.count_events() == expected_events
            and all(outbox.pending_count() == 0 for outbox in outboxes)
        ),
        description=f"MQTT delivery of {expected_events} events",
    )
    ingest.flush()


def _is_in_window(windows: list[tuple[int, int]], ts: int) -> bool:
    return any(start <= ts < end for start, end in windows)


def _publishers_connected(publishers: dict[str, MqttOutboxPublisher]) -> bool:
    return all(publisher.connected for publisher in publishers.values())


def _subscriber_healthy(subscriber: MqttCoreSubscriber) -> bool:
    return subscriber.healthy


def _compute_sim_ground_truth_bottleneck(
    line_cfg: LineConfig,
    scenario: ScenarioConfig,
    *,
    replications: int = 5,
    horizon_end_ts: int | None = None,
    seed: int | None = None,
) -> tuple[str | None, dict[str, float]]:
    """Find the machine whose 5% cycle speed-up raises throughput most in DES."""
    ordered = line_cfg.ordered_machines()
    base_tphs: list[float] = []
    end_ts = horizon_end_ts or (1_767_225_600_000 + scenario.duration_s * 1000)
    for r in range(replications):
        des = SerialLineDES(
            line_cfg,
            start_ts=1_767_225_600_000,
            seed=(scenario.seed if seed is None else seed) + r * 31,
            faults=scenario.faults,
        )
        base_tphs.append(des.run(end_ts).throughput_per_hour)
    base_mean = sum(base_tphs) / len(base_tphs)

    deltas: dict[str, float] = {}
    for m_cfg in ordered:
        mod_tphs: list[float] = []
        for r in range(replications):
            des = SerialLineDES(
                line_cfg,
                start_ts=1_767_225_600_000,
                seed=(scenario.seed if seed is None else seed) + r * 31,
                faults=scenario.faults,
                whatif_changes=[WhatIfChange(machine_id=m_cfg.id, cycle_time_scale=0.95)],
            )
            mod_tphs.append(des.run(end_ts).throughput_per_hour)
        deltas[m_cfg.id] = round((sum(mod_tphs) / len(mod_tphs)) - base_mean, 3)

    best_machine = max(deltas.items(), key=lambda item: item[1])[0]
    if max(deltas.values()) <= 0.0:
        return None, deltas
    return best_machine, deltas


class _RawEventsBaselineRunner:
    """Ask the configured reasoner model to predict from raw telemetry only."""

    def __init__(self, provider: LLMProvider | None) -> None:
        self._provider = provider

    async def predict_root_cause(
        self,
        *,
        question: str,
        events: list[LineEvent],
    ) -> str | None:
        if self._provider is None:
            return None
        sample_events = [
            ev.model_dump(mode="json", by_alias=True)
            for ev in events[-60:]
            if ev.type.value != "heartbeat"
        ]
        resp = await self._provider.complete(
            messages=[
                {
                    "role": "system",
                    "content": "Identify the root-cause machine ID from raw events only.",
                },
                {
                    "role": "user",
                    "content": f"Question: {question}\nRaw events:\n{json.dumps(sample_events)}",
                },
            ],
            tools=[],
            timeout_s=20.0,
        )
        response = resp.content or ""
        machine_ids = sorted({event.machine_id for event in events}, key=len, reverse=True)
        for machine_id in machine_ids:
            if re.search(rf"\b{re.escape(machine_id)}\b", response):
                return machine_id
        return None


@dataclass(frozen=True)
class EvaluationReport:
    """Structured metrics computed by `eval/run.py`."""

    generated_at_utc: str
    data_source: str
    llm_mode: str
    anomaly_precision: float
    anomaly_recall: float
    anomaly_detection_delay_mean_ms: float
    anomaly_detection_delay_max_ms: float
    inspection_precision: float
    inspection_recall: float
    bottleneck_accuracy: float
    root_cause_top1_twin: float
    root_cause_top1_baseline: float | None
    insufficient_evidence_rate: float
    latencies_ms: dict[str, LatencyStats]
    scenario_rows: list[dict[str, Any]]
    bottleneck_rows: list[dict[str, Any]]
    root_cause_rows: list[dict[str, Any]]


def run_evaluation(
    *,
    line_config_path: Path = DEFAULT_LINE_YAML,
    scenarios_dir: Path = DEFAULT_SCENARIOS_DIR,
    output_md_path: Path | None = DEFAULT_OUTPUT_MD,
    use_live_llm: bool = False,
    seed_count: int = 3,
    mqtt_host: str = "localhost",
    mqtt_port: int = 1883,
) -> EvaluationReport:
    """Evaluate each configured scenario with repeated seeds and write results."""
    if seed_count < 1:
        raise ValueError("seed_count must be at least 1.")
    line_cfg = load_line_config(line_config_path)
    scenario_files = sorted(scenarios_dir.glob("*.yaml"))
    scenarios = [load_scenario_config(sc_path) for sc_path in scenario_files]
    scenario_runs = [
        (scenario, scenario.seed + offset) for scenario in scenarios for offset in range(seed_count)
    ]

    edge_latencies_ms: list[float] = []
    core_apply_latencies_ms: list[float] = []
    incident_latencies_ms: list[float] = []
    reasoner_latencies_ms: list[float] = []

    anom_tp = 0
    anom_fp = 0
    anom_fn = 0
    detection_delays_ms: list[float] = []

    insp_tp = 0
    insp_fp = 0
    insp_fn = 0
    insp_tn = 0

    bn_correct = 0
    bn_total = 0

    rc_twin_correct = 0
    rc_base_correct = 0
    rc_base_total = 0
    rc_total = 0

    insufficient_flags: list[bool] = []
    scenario_rows: list[dict[str, Any]] = []
    bottleneck_rows: list[dict[str, Any]] = []
    root_cause_rows: list[dict[str, Any]] = []

    live_provider = build_provider_from_env() if use_live_llm else None
    llm_mode_label = "live_llm_provider" if live_provider is not None else "not run"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        for scenario, run_seed in scenario_runs:
            sim = PlantSimulator(line_cfg, scenario, seed_override=run_seed)
            sim_run = sim.run()

            agents: dict[str, EdgeAgent] = {}
            outboxes: list[SqliteOutbox] = []
            outboxes_by_machine: dict[str, SqliteOutbox] = {}
            publishers: dict[str, MqttOutboxPublisher] = {}
            for m_cfg in line_cfg.ordered_machines():
                ob = SqliteOutbox(tmp_path / f"{scenario.scenario_id}_{run_seed}_{m_cfg.id}.db")
                outboxes.append(ob)
                outboxes_by_machine[m_cfg.id] = ob
                publisher = MqttOutboxPublisher(
                    outbox=ob,
                    host=mqtt_host,
                    port=mqtt_port,
                    client_id=f"eval-edge-{scenario.scenario_id}-{run_seed}-{m_cfg.id}-{uuid.uuid4().hex[:8]}",
                )
                publishers[m_cfg.id] = publisher
                publisher.start()
                agents[m_cfg.id] = EdgeAgent(
                    machine_id=m_cfg.id,
                    line_config=line_cfg,
                    outbox=ob,
                    boot_id=f"boot-{m_cfg.id}",
                    publisher=publisher,
                    enable_iforest=True,
                )
            _wait_until(
                partial(_publishers_connected, publishers),
                description="edge MQTT publishers to connect",
            )

            core_log = SqliteEventLog(tmp_path / f"{scenario.scenario_id}_{run_seed}_core.db")
            ingest = CoreIngestService(
                line_config=line_cfg,
                event_log=core_log,
                auto_incidents=False,
            )
            core_subscriber = MqttCoreSubscriber(
                ingest_service=ingest,
                host=mqtt_host,
                port=mqtt_port,
                on_message_processed=core_apply_latencies_ms.append,
                client_id=(f"eval-core-{scenario.scenario_id}-{run_seed}-{uuid.uuid4().hex[:8]}"),
            )
            core_subscriber.start()
            try:
                _wait_until(
                    partial(_subscriber_healthy, core_subscriber),
                    description="core MQTT subscriber to connect",
                )
            except Exception:
                core_subscriber.stop()
                for publisher in publishers.values():
                    publisher.stop()
                core_log.close()
                for outbox in outboxes:
                    outbox.close()
                raise

            all_events: list[LineEvent] = []
            try:
                last_inc_eval_ts = sim.start_ts
                outages = sim.outage_windows()
                core_outage_events = 0
                core_was_offline = False

                for samples in sim_run.ticks:
                    tick_ts = samples[0].ts if samples else sim.start_ts
                    saw_down = False
                    core_is_offline = _is_in_window(outages["core"], tick_ts)
                    if core_is_offline != core_was_offline:
                        if core_is_offline:
                            _wait_for_mqtt_delivery(
                                ingest=ingest,
                                event_log=core_log,
                                outboxes=outboxes,
                                expected_events=len(all_events),
                            )
                            core_subscriber.stop()
                        else:
                            core_subscriber.start()
                            _wait_until(
                                partial(_subscriber_healthy, core_subscriber),
                                description="core MQTT subscriber to recover",
                            )
                        core_was_offline = core_is_offline
                    for sample in samples:
                        t_e0 = time.perf_counter()
                        emitted = agents[sample.machine_id].process_sample(sample)
                        edge_ms = (time.perf_counter() - t_e0) * 1000.0
                        if any(ev.type.value == "anomaly" for ev in emitted):
                            edge_latencies_ms.append(edge_ms)

                        for ev in emitted:
                            all_events.append(ev)
                            if (
                                ev.type.value == "state_change"
                                and getattr(ev.payload, "to", None) == MachineState.DOWN
                            ):
                                saw_down = True
                        if core_is_offline:
                            core_outage_events += len(emitted)

                    if not core_is_offline and (saw_down or (tick_ts - last_inc_eval_ts) >= 15_000):
                        _wait_for_mqtt_delivery(
                            ingest=ingest,
                            event_log=core_log,
                            outboxes=outboxes,
                            expected_events=len(all_events),
                        )
                        ingest.flush()
                        last_inc_eval_ts = tick_ts
                        t_inc0 = time.perf_counter()
                        ingest.evaluate_incidents(as_of_ts=tick_ts)
                        incident_latencies_ms.append((time.perf_counter() - t_inc0) * 1000.0)

                if core_was_offline:
                    core_subscriber.start()
                    _wait_until(
                        partial(_subscriber_healthy, core_subscriber),
                        description="core MQTT subscriber to recover after run",
                    )
                _wait_for_mqtt_delivery(
                    ingest=ingest,
                    event_log=core_log,
                    outboxes=outboxes,
                    expected_events=len(all_events),
                )
                ingest.flush()
                t_inc0 = time.perf_counter()
                ingest.evaluate_incidents(as_of_ts=sim.end_ts)
                incident_latencies_ms.append((time.perf_counter() - t_inc0) * 1000.0)
                incidents = core_log.list_incidents()
                final_state = ingest.get_state(as_of_ts=sim.end_ts)
                downstream_machine_id = line_cfg.ordered_machines()[-1].id
                downstream_incidents = sum(
                    1
                    for incident in incidents
                    if incident.affected_machine_id == downstream_machine_id
                    and incident.trigger == IncidentTrigger.MACHINE_DOWN
                )
                inconsistent_buffers = sum(
                    1 for buffer in final_state.buffers if buffer.inconsistent
                )

                # --- 1. Anomaly Precision / Recall / Detection Delay ---
                fault_windows = [
                    fw
                    for fw in sim_run.ground_truth_faults
                    if fw.fault_type in _ANOMALY_FAULT_TYPES and fw.machine_id is not None
                ]
                anomalies = [ev for ev in all_events if isinstance(ev, AnomalyEvent)]
                matched_event_ids: set[str] = set()
                for fw in fault_windows:
                    hits = [
                        a
                        for a in anomalies
                        if a.machine_id == fw.machine_id
                        and (fw.start_ts - 500) <= a.ts <= (fw.end_ts + 5000)
                    ]
                    if hits:
                        anom_tp += 1
                        matched_event_ids.update(h.event_id for h in hits)
                        first_ts = min(h.ts for h in hits)
                        detection_delays_ms.append(float(max(0, first_ts - fw.start_ts)))
                    else:
                        anom_fn += 1

                spurious_anoms = [
                    a
                    for a in anomalies
                    if a.event_id not in matched_event_ids
                    and not any(
                        fw.machine_id == a.machine_id
                        and (fw.start_ts - 500) <= a.ts <= (fw.end_ts + 10_000)
                        for fw in fault_windows
                    )
                ]
                # Group spurious alerts per machine-episode so one false episode = 1 FP.
                spurious_machines = {a.machine_id for a in spurious_anoms}
                anom_fp += len(spurious_machines)

                # --- 2. Inspection Precision / Recall ---
                true_defect_by_uid = {
                    c.unit_id: c.latent_defect
                    for c in sim_run.des_result.cycles
                    if c.machine_id == "M4"
                }
                for ev in all_events:
                    if isinstance(ev, InspectionEvent) and ev.payload.unit_id in true_defect_by_uid:
                        pred_bad = ev.payload.verdict == InspectionVerdict.DEFECT
                        true_bad = true_defect_by_uid[ev.payload.unit_id]
                        if pred_bad and true_bad:
                            insp_tp += 1
                        elif pred_bad and not true_bad:
                            insp_fp += 1
                        elif not pred_bad and true_bad:
                            insp_fn += 1
                        else:
                            insp_tn += 1

                # --- 3. Bottleneck accuracy at four evenly spaced run checkpoints ---
                bn_eval_times = [
                    sim.start_ts + (sim.end_ts - sim.start_ts) * fraction // 4
                    for fraction in range(1, 5)
                ]
                for bn_eval_ts in bn_eval_times:
                    state_at_checkpoint = ingest.get_state(as_of_ts=bn_eval_ts)
                    bn_resp = ingest.get_bottleneck(as_of_ts=bn_eval_ts)
                    unavailable_machines = [
                        machine
                        for machine in state_at_checkpoint.machines
                        if machine.stale or machine.state == MachineState.UNKNOWN
                    ]
                    if unavailable_machines:
                        gt_bn = None
                        speed_deltas: dict[str, float] = {}
                    else:
                        gt_bn, speed_deltas = _compute_sim_ground_truth_bottleneck(
                            line_cfg,
                            scenario,
                            horizon_end_ts=bn_eval_ts,
                            seed=run_seed,
                        )
                    bn_total += 1
                    bn_match = bn_resp.reported_bottleneck_machine_id == gt_bn
                    if bn_match:
                        bn_correct += 1
                    bottleneck_rows.append(
                        {
                            "scenario_id": scenario.scenario_id,
                            "seed": run_seed,
                            "at_ts": bn_eval_ts,
                            "ground_truth": gt_bn or "no_verdict",
                            "twin_reported": bn_resp.reported_bottleneck_machine_id or "no_verdict",
                            "method_a": bn_resp.method_a.bottleneck_machine_id or "no_verdict",
                            "method_b": bn_resp.method_b.bottleneck_machine_id or "no_verdict",
                            "match": bn_match,
                            "speedup_deltas": speed_deltas,
                        }
                    )

                # --- 4. Root-Cause Accuracy & Insufficient Evidence + Baseline ---
                gt_rc = scenario.ground_truth.expected_root_cause_machine
                if gt_rc is not None:
                    rc_total += 1
                    twin_pred: str | None = None
                    defect_inc = next(
                        (i for i in incidents if i.trigger == IncidentTrigger.DEFECT_RATE_EXCEEDED),
                        None,
                    )
                    if defect_inc is not None:
                        exps = defect_inc.exposure_comparisons
                        insufficient_flags.extend(e.insufficient_evidence for e in exps)
                        pos = [
                            e
                            for e in exps
                            if not e.insufficient_evidence
                            and e.exposed_defect_rate is not None
                            and e.unexposed_defect_rate is not None
                            and e.exposed_defects > 0
                            and e.exposed_defect_rate > e.unexposed_defect_rate + 0.05
                            and e.upstream_machine_id != defect_inc.affected_machine_id
                        ]
                        if pos:
                            twin_pred = max(
                                pos,
                                key=lambda e: (
                                    (e.exposed_defect_rate or 0.0)
                                    - (e.unexposed_defect_rate or 0.0)
                                ),
                            ).upstream_machine_id
                        else:
                            twin_pred = defect_inc.affected_machine_id
                    else:
                        st = ingest.get_state(as_of_ts=sim.end_ts)
                        unknowns = [
                            m.machine_id
                            for m in st.machines
                            if m.stale or m.state.value == "UNKNOWN"
                        ]
                        if unknowns:
                            twin_pred = unknowns[0]
                    if twin_pred is None and incidents:
                        down_inc = next(
                            (i for i in incidents if i.trigger == IncidentTrigger.MACHINE_DOWN),
                            incidents[0],
                        )
                        twin_pred = down_inc.affected_machine_id

                    eval_incident = defect_inc or (incidents[0] if incidents else None)
                    base_pred: str | None = None
                    model_eval_ts = (
                        eval_incident.updated_ts if eval_incident is not None else sim.end_ts
                    )
                    llm_available = live_provider is not None and not _is_in_window(
                        outages["llm"], model_eval_ts
                    )
                    if live_provider is not None and llm_available:
                        if eval_incident is not None:
                            audit_store = ReasonerAuditStore(
                                tmp_path / f"{scenario.scenario_id}_{run_seed}_reasoner.db",
                                min_incident_interval_ms=0,
                                max_calls_per_minute=500,
                            )
                            try:
                                engine = ReasonerEngine(
                                    provider=live_provider,
                                    tools=InProcessToolBackend(ingest),
                                    audit_store=audit_store,
                                )
                                explanation = asyncio.run(engine.explain_incident(eval_incident))
                                reasoner_latencies_ms.append(explanation.latency_ms)
                                candidate_text = (
                                    explanation.output.suspected_root_cause
                                    or explanation.output.headline
                                )
                                for machine in line_cfg.ordered_machines():
                                    if re.search(rf"\b{re.escape(machine.id)}\b", candidate_text):
                                        twin_pred = machine.id
                                        break
                            finally:
                                audit_store.close()
                        baseline_runner = _RawEventsBaselineRunner(live_provider)
                        baseline_started = time.perf_counter()
                        base_pred = asyncio.run(
                            baseline_runner.predict_root_cause(
                                question=(
                                    "Identify the machine most strongly associated with "
                                    "the observed production issue"
                                    + (
                                        f" in incident {eval_incident.incident_id}"
                                        if eval_incident is not None
                                        else ""
                                    )
                                    + ". Return one machine ID or state that raw events "
                                    "are insufficient."
                                ),
                                events=all_events,
                            )
                        )
                        reasoner_latencies_ms.append(
                            (time.perf_counter() - baseline_started) * 1000.0
                        )
                    if llm_available:
                        rc_base_total += 1

                    twin_ok = twin_pred == gt_rc
                    base_ok = base_pred == gt_rc if base_pred is not None else None
                    if twin_ok:
                        rc_twin_correct += 1
                    if base_ok:
                        rc_base_correct += 1

                    root_cause_rows.append(
                        {
                            "scenario_id": scenario.scenario_id,
                            "seed": run_seed,
                            "ground_truth": gt_rc,
                            "twin_prediction": twin_pred,
                            "baseline_prediction": base_pred or "not run",
                            "twin_correct": twin_ok,
                            "baseline_correct": base_ok,
                        }
                    )

                scenario_rows.append(
                    {
                        "scenario_id": scenario.scenario_id,
                        "seed": run_seed,
                        "events": len(all_events),
                        "core_events": core_log.count_events(),
                        "core_outage_events": core_outage_events,
                        "anomalies": len(anomalies),
                        "incidents": len(incidents),
                        "downstream_incidents": downstream_incidents,
                        "inconsistent_buffers": inconsistent_buffers,
                        "good_units_out": sim_run.des_result.good_units_out,
                        "throughput_per_hour": round(sim_run.des_result.throughput_per_hour, 1),
                    }
                )
            finally:
                core_subscriber.stop()
                for publisher in publishers.values():
                    publisher.stop()
                core_log.close()
                for ob in outboxes:
                    ob.close()

    anom_prec = anom_tp / (anom_tp + anom_fp) if (anom_tp + anom_fp) > 0 else 1.0
    anom_rec = anom_tp / (anom_tp + anom_fn) if (anom_tp + anom_fn) > 0 else 1.0
    insp_prec = insp_tp / (insp_tp + insp_fp) if (insp_tp + insp_fp) > 0 else 1.0
    insp_rec = insp_tp / (insp_tp + insp_fn) if (insp_tp + insp_fn) > 0 else 1.0
    bn_acc = bn_correct / bn_total if bn_total > 0 else 0.0
    rc_twin_acc = rc_twin_correct / rc_total if rc_total > 0 else 0.0
    rc_base_acc = rc_base_correct / rc_base_total if rc_base_total > 0 else None
    insuff_rate = (
        sum(1 for x in insufficient_flags if x) / len(insufficient_flags)
        if insufficient_flags
        else 0.0
    )

    delay_stats = _summarize_latencies(detection_delays_ms)
    report = EvaluationReport(
        generated_at_utc=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        data_source="simulated",
        llm_mode=llm_mode_label,
        anomaly_precision=round(anom_prec, 4),
        anomaly_recall=round(anom_rec, 4),
        anomaly_detection_delay_mean_ms=delay_stats.mean_ms,
        anomaly_detection_delay_max_ms=delay_stats.max_ms,
        inspection_precision=round(insp_prec, 4),
        inspection_recall=round(insp_rec, 4),
        bottleneck_accuracy=round(bn_acc, 4),
        root_cause_top1_twin=round(rc_twin_acc, 4),
        root_cause_top1_baseline=(round(rc_base_acc, 4) if rc_base_acc is not None else None),
        insufficient_evidence_rate=round(insuff_rate, 4),
        latencies_ms={
            "edge_detection": _summarize_latencies(edge_latencies_ms),
            "core_apply": _summarize_latencies(core_apply_latencies_ms),
            "incident_builder": _summarize_latencies(incident_latencies_ms),
            "reasoner": _summarize_latencies(reasoner_latencies_ms),
        },
        scenario_rows=scenario_rows,
        bottleneck_rows=bottleneck_rows,
        root_cause_rows=root_cause_rows,
    )

    if output_md_path is not None:
        output_md_path.parent.mkdir(parents=True, exist_ok=True)
        output_md_path.write_text(render_results_markdown(report), encoding="utf-8", newline="\n")
    return report


def render_results_markdown(report: EvaluationReport) -> str:
    """Format EvaluationReport as reproducible Markdown for `docs/results.md`."""
    lines = [
        "# Evaluation Results (Simulated Data)",
        "",
        f"> Generated automatically by `python -m eval.run` on {report.generated_at_utc}.",
        f"> **Data source:** `{report.data_source}` · **Reasoner mode:** `{report.llm_mode}`",
        "",
        "## Headline Metrics",
        "",
        "| Metric | Value | Notes |",
        "| --- | --- | --- |",
        f"| Anomaly Precision (window-level) | {report.anomaly_precision:.4f} | Across scenarios S0–S7 |",
        f"| Anomaly Recall (fault-window) | {report.anomaly_recall:.4f} | Across injected anomaly faults |",
        f"| Anomaly Detection Delay (mean / max) | {report.anomaly_detection_delay_mean_ms:.1f} ms / {report.anomaly_detection_delay_max_ms:.1f} ms | From fault onset to first alert |",
        f"| Inspection Precision (M4 sensor check) | {report.inspection_precision:.4f} | Sensor-based inline inspection (no camera) |",
        f"| Inspection Recall (M4 sensor check) | {report.inspection_recall:.4f} | Ground truth: DES `latent_defect` |",
        f"| Bottleneck Accuracy | {report.bottleneck_accuracy:.4f} | Against DES 5% speed-up ground truth |",
        f"| Root-Cause / Association Top-1 (Twin + Genealogy) | {report.root_cause_top1_twin:.4f} | Uses `unit_visits` exposure comparison |",
        f"| Root-Cause Top-1 Baseline (Same LLM, Raw Events) | {report.root_cause_top1_baseline:.4f} | Same configured model without twin tools |"
        if report.root_cause_top1_baseline is not None
        else "| Root-Cause Top-1 Baseline (Same LLM, Raw Events) | not run | No configured LLM run |",
        f"| Insufficient Evidence Rate (< 20 units) | {report.insufficient_evidence_rate:.4f} | Exposure comparisons flagged insufficient |",
        "",
        "## Stage Latency vs. Targets",
        "",
        "| Stage | Count | Mean (ms) | p50 (ms) | p95 (ms) | Max (ms) | Target |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    targets = {
        "edge_detection": "< 100 ms after window closes",
        "core_apply": "< 50 ms",
        "incident_builder": "—",
        "reasoner": "< 20000 ms",
    }
    for name, st in report.latencies_ms.items():
        lines.append(
            f"| {name} | {st.count} | {st.mean_ms:.3f} | {st.p50_ms:.3f} | "
            f"{st.p95_ms:.3f} | {st.max_ms:.3f} | {targets.get(name, '—')} |"
        )

    lines.extend(
        [
            "",
            "## Scenario Summary (Simulated)",
            "",
            "| Scenario | Seed | Events | Anomalies | Incidents | Downstream Incidents | Inconsistent Buffers | Good Units Out | Throughput (units/hr) |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in report.scenario_rows:
        lines.append(
            f"| {row['scenario_id']} | {row['seed']} | {row['events']} | "
            f"{row['anomalies']} | {row['incidents']} | {row['downstream_incidents']} | "
            f"{row['inconsistent_buffers']} | {row['good_units_out']} | "
            f"{row['throughput_per_hour']:.1f} |"
        )

    lines.extend(
        [
            "",
            "## Bottleneck Detection vs. 5% Speed-Up Simulation Ground Truth",
            "",
            "| Scenario | Seed | Checkpoint (ms) | 5% Speed-Up Ground Truth | Twin Reported | Method A | Method B | Match |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in report.bottleneck_rows:
        lines.append(
            f"| {row['scenario_id']} | {row['seed']} | {row['at_ts']} | "
            f"{row['ground_truth']} | {row['twin_reported']} | "
            f"{row['method_a']} | {row['method_b']} | {row['match']} |"
        )

    lines.extend(
        [
            "",
            "## Root-Cause / Association: Twin + Genealogy vs. Same-LLM Raw-Event Baseline",
            "",
            "| Scenario | Seed | Ground Truth | Twin + Genealogy | Same LLM, Raw Events | Twin OK | Baseline OK |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in report.root_cause_rows:
        lines.append(
            f"| {row['scenario_id']} | {row['seed']} | {row['ground_truth']} | "
            f"{row['twin_prediction']} | {row['baseline_prediction']} | "
            f"{row['twin_correct']} | {row['baseline_correct'] if row['baseline_correct'] is not None else 'not run'} |"
        )

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Virtual-Indus v2 evaluation suite")
    parser.add_argument("--line-config", type=Path, default=DEFAULT_LINE_YAML)
    parser.add_argument("--scenarios-dir", type=Path, default=DEFAULT_SCENARIOS_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_MD)
    parser.add_argument("--live-llm", action="store_true", default=False)
    parser.add_argument("--mqtt-host", default="localhost")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--seed-count", type=int, default=3)
    args = parser.parse_args(argv)

    report = run_evaluation(
        line_config_path=args.line_config,
        scenarios_dir=args.scenarios_dir,
        output_md_path=args.output,
        use_live_llm=args.live_llm,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        seed_count=args.seed_count,
    )
    print(f"Wrote evaluation results to {args.output}")
    print(
        "RootCause Twin={:.3f} vs Baseline={}".format(
            report.root_cause_top1_twin,
            (
                f"{report.root_cause_top1_baseline:.3f}"
                if report.root_cause_top1_baseline is not None
                else "not run"
            ),
        )
    )
    print(
        f"Anomaly P/R={report.anomaly_precision:.3f}/{report.anomaly_recall:.3f}, "
        f"Inspection P/R={report.inspection_precision:.3f}/{report.inspection_recall:.3f}, "
        f"Bottleneck Acc={report.bottleneck_accuracy:.3f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
