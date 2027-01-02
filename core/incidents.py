"""Unit genealogy tracing, exposure comparison, and deterministic incident builder."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from contracts import (
    BottleneckStatus,
    ExposureComparison,
    IncidentRecord,
    IncidentStatus,
    IncidentTrigger,
    InspectionVerdict,
    LineConfig,
    MachineState,
    ProvenanceTag,
    RecommendationItem,
    UnitVisitRecord,
    WhatIfChange,
    WhatIfRequest,
)

from .bottleneck import compute_bottleneck_response
from .event_log import SqliteEventLog
from .metrics import compute_metrics_response
from .twin import AnomalyRecord, TwinState
from .whatif import run_what_if


@dataclass(frozen=True)
class AnomalyEpisode:
    """Contiguous anomaly interval constructed strictly from edge AnomalyEvents."""

    machine_id: str
    signal: str
    kinds: list[str]
    start_ts: int
    end_ts: int
    event_ids: list[str]


def trace_units(
    twin: TwinState,
    *,
    unit_ids: list[str] | None = None,
    machine_id: str | None = None,
    verdict: InspectionVerdict | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Trace unit genealogy paths across machines using recorded or FIFO-inferred visits."""
    selected_ids: list[str]
    if unit_ids is not None:
        selected_ids = list(dict.fromkeys(unit_ids))
    else:
        matched: list[str] = []
        seen: set[str] = set()
        for visit in reversed(twin.unit_visits):
            if machine_id is not None and visit.machine_id != machine_id:
                continue
            effective_verdict = visit.verdict or twin.unit_verdicts.get(visit.unit_id)
            if verdict is not None and effective_verdict != verdict:
                continue
            if visit.unit_id not in seen:
                seen.add(visit.unit_id)
                matched.append(visit.unit_id)
            if len(matched) >= limit:
                break
        selected_ids = list(reversed(matched))

    visits_by_unit: dict[str, list[UnitVisitRecord]] = {}
    selected_set = set(selected_ids)
    for visit in twin.unit_visits:
        if visit.unit_id in selected_set:
            visits_by_unit.setdefault(visit.unit_id, []).append(visit)

    traces: list[dict[str, Any]] = []
    for uid in selected_ids[:limit]:
        chain = sorted(visits_by_unit.get(uid, []), key=lambda v: (v.in_ts, v.machine_id))
        traces.append(
            {
                "unit_id": uid,
                "verdict": (twin.unit_verdicts[uid].value if uid in twin.unit_verdicts else None),
                "visits": [v.model_dump(mode="json") for v in chain],
            }
        )
    return traces


def _cluster_anomaly_episodes(
    anomalies: list[AnomalyRecord],
    *,
    max_gap_ms: int,
    onset_margin_ms: int = 1000,
) -> list[AnomalyEpisode]:
    """Group periodic anomaly events on `(machine_id, signal)` into continuous episodes."""
    by_key: dict[tuple[str, str], list[AnomalyRecord]] = {}
    for anom in anomalies:
        # Cycle delay is a consequence/symptom on cycle completion; keep physical signals + iforest.
        by_key.setdefault((anom.machine_id, anom.signal), []).append(anom)

    episodes: list[AnomalyEpisode] = []
    for (mid, sig), items in sorted(by_key.items()):
        ordered = sorted(items, key=lambda a: a.ts)
        cur_group: list[AnomalyRecord] = [ordered[0]]
        for item in ordered[1:]:
            if (item.ts - cur_group[-1].ts) <= max_gap_ms:
                cur_group.append(item)
            else:
                episodes.append(
                    AnomalyEpisode(
                        machine_id=mid,
                        signal=sig,
                        kinds=sorted({a.kind for a in cur_group}),
                        start_ts=max(0, cur_group[0].ts - onset_margin_ms),
                        end_ts=cur_group[-1].ts,
                        event_ids=[a.event_id for a in cur_group],
                    )
                )
                cur_group = [item]
        episodes.append(
            AnomalyEpisode(
                machine_id=mid,
                signal=sig,
                kinds=sorted({a.kind for a in cur_group}),
                start_ts=max(0, cur_group[0].ts - onset_margin_ms),
                end_ts=cur_group[-1].ts,
                event_ids=[a.event_id for a in cur_group],
            )
        )
    return episodes


def compare_exposure(
    twin: TwinState,
    line_config: LineConfig,
    *,
    affected_machine_id: str,
    upstream_machine_id: str | None = None,
    signal: str | None = None,
    as_of_ts: int | None = None,
) -> list[ExposureComparison]:
    """Compare defect rates of units exposed vs. unexposed to each upstream anomaly.

    Uses unit genealogy (`unit_visits`) rather than wall-clock lags, labels findings
    as associations (never causes), and flags groups with fewer than 20 units as
    'insufficient evidence'.
    """
    eval_ts = (
        as_of_ts
        if as_of_ts is not None
        else (twin.last_event_ts if twin.last_event_ts is not None else 0)
    )
    ordered = line_config.ordered_machines()
    stage_idx = {m.id: idx for idx, m in enumerate(ordered)}
    if affected_machine_id not in stage_idx:
        return []
    affected_stage = stage_idx[affected_machine_id]
    min_samples = line_config.incidents.min_exposure_samples

    # Collect all inspected units at affected_machine_id up to eval_ts.
    inspected_visits = [
        v
        for v in twin.unit_visits
        if v.machine_id == affected_machine_id
        and (v.out_ts is None or v.out_ts <= eval_ts)
        and (v.verdict is not None or v.unit_id in twin.unit_verdicts)
    ]
    if not inspected_visits:
        return []

    inspected_verdicts: dict[str, InspectionVerdict] = {}
    for v in inspected_visits:
        verdict = v.verdict or twin.unit_verdicts.get(v.unit_id)
        if verdict is not None:
            inspected_verdicts[v.unit_id] = verdict

    # Map upstream visits for every inspected unit.
    visits_by_machine_unit: dict[tuple[str, str], list[UnitVisitRecord]] = {}
    for v in twin.unit_visits:
        if v.unit_id in inspected_verdicts:
            visits_by_machine_unit.setdefault((v.machine_id, v.unit_id), []).append(v)

    candidate_upstreams = [
        m.id
        for m in ordered
        if stage_idx[m.id] <= affected_stage
        and (upstream_machine_id is None or m.id == upstream_machine_id)
    ]
    max_gap_ms = max(12_000, line_config.edge.window_ms * 3)

    comparisons: list[ExposureComparison] = []
    for up_mid in candidate_upstreams:
        anoms = [
            a
            for a in twin.machines[up_mid].anomalies
            if a.ts <= eval_ts and (signal is None or a.signal == signal)
        ]
        if not anoms:
            continue
        episodes = _cluster_anomaly_episodes(anoms, max_gap_ms=max_gap_ms)

        # Group episodes by signal across the lookback period so one continuous evaluation covers that signal.
        episodes_by_sig: dict[str, list[AnomalyEpisode]] = {}
        for ep in episodes:
            episodes_by_sig.setdefault(ep.signal, []).append(ep)

        for sig_name, sig_eps in sorted(episodes_by_sig.items()):
            exposed_units: set[str] = set()
            unexposed_units: set[str] = set()
            for uid in inspected_verdicts:
                up_visits = visits_by_machine_unit.get((up_mid, uid), [])
                if not up_visits:
                    continue
                is_exposed = any(
                    (uv.out_ts if uv.out_ts is not None else uv.in_ts) >= ep.start_ts
                    and uv.in_ts <= ep.end_ts
                    for uv in up_visits
                    for ep in sig_eps
                )
                if is_exposed:
                    exposed_units.add(uid)
                else:
                    unexposed_units.add(uid)

            exp_total = len(exposed_units)
            exp_defects = sum(
                1 for u in exposed_units if inspected_verdicts[u] == InspectionVerdict.DEFECT
            )
            unexp_total = len(unexposed_units)
            unexp_defects = sum(
                1 for u in unexposed_units if inspected_verdicts[u] == InspectionVerdict.DEFECT
            )
            exp_rate = round(exp_defects / exp_total, 4) if exp_total > 0 else None
            unexp_rate = round(unexp_defects / unexp_total, 4) if unexp_total > 0 else None
            insufficient = exp_total < min_samples or unexp_total < min_samples

            if insufficient:
                summary = (
                    f"Insufficient evidence for {up_mid} {sig_name} association: "
                    f"exposed {exp_defects}/{exp_total} vs unexposed {unexp_defects}/{unexp_total} "
                    f"(requires >= {min_samples} units in each group)."
                )
            elif (
                exp_rate is not None
                and unexp_rate is not None
                and exp_defects > 0
                and exp_rate > unexp_rate + 0.05
            ):
                summary = (
                    f"Positive defect association observed for {up_mid} {sig_name}: "
                    f"exposed {exp_defects}/{exp_total} ({exp_rate:.1%}) vs "
                    f"unexposed {unexp_defects}/{unexp_total} ({unexp_rate:.1%})."
                )
            else:
                exp_pct = f"{exp_rate:.1%}" if exp_rate is not None else "n/a"
                unexp_pct = f"{unexp_rate:.1%}" if unexp_rate is not None else "n/a"
                summary = (
                    f"No positive defect association observed for {up_mid} {sig_name}: "
                    f"exposed {exp_defects}/{exp_total} ({exp_pct}) vs "
                    f"unexposed {unexp_defects}/{unexp_total} ({unexp_pct})."
                )

            supporting_ids = [eid for ep in sig_eps for eid in ep.event_ids][:20]
            comparisons.append(
                ExposureComparison(
                    upstream_machine_id=up_mid,
                    anomaly_kind=",".join(sorted({k for ep in sig_eps for k in ep.kinds})),
                    anomaly_signal=sig_name,
                    exposed_total=exp_total,
                    exposed_defects=exp_defects,
                    exposed_defect_rate=exp_rate,
                    unexposed_total=unexp_total,
                    unexposed_defects=unexp_defects,
                    unexposed_defect_rate=unexp_rate,
                    insufficient_evidence=insufficient,
                    association_summary=summary,
                    supporting_event_ids=supporting_ids,
                    provenance=ProvenanceTag.INFERENCE,
                )
            )

    return comparisons


def collect_genealogy_linked_events(
    twin: TwinState,
    line_config: LineConfig,
    *,
    affected_machine_id: str,
    as_of_ts: int,
    max_events: int = 30,
) -> list[str]:
    """Attach events on affected and upstream machines linked by unit genealogy."""
    ordered = line_config.ordered_machines()
    stage_idx = {m.id: idx for idx, m in enumerate(ordered)}
    affected_stage = stage_idx.get(affected_machine_id, len(ordered) - 1)
    lookback_ms = line_config.incidents.incident_lookback_ms
    win_start = max(0, as_of_ts - lookback_ms)

    # Identify units of interest at affected_machine_id (prefer defective units when present).
    defective_units = {
        ins.unit_id
        for ins in twin.machines[affected_machine_id].inspections
        if ins.verdict == InspectionVerdict.DEFECT and win_start <= ins.ts <= as_of_ts
    }
    target_units = defective_units or {
        v.unit_id
        for v in twin.unit_visits
        if v.machine_id == affected_machine_id
        and (v.out_ts is None or win_start <= v.out_ts <= as_of_ts)
    }

    # Build upstream visit windows per machine for those traced units.
    upstream_visit_windows: dict[str, list[tuple[int, int]]] = {}
    for v in twin.unit_visits:
        if v.unit_id in target_units and stage_idx.get(v.machine_id, 999) <= affected_stage:
            upstream_visit_windows.setdefault(v.machine_id, []).append(
                (max(0, v.in_ts - 1000), v.out_ts if v.out_ts is not None else as_of_ts)
            )

    linked_ids: list[str] = []
    seen: set[str] = set()

    def _add(eid: str) -> None:
        if eid not in seen:
            seen.add(eid)
            linked_ids.append(eid)

    # Balance affected inspections, affected anomalies, upstream genealogy anomalies, and state changes.
    defect_eids = [
        ins.event_id
        for ins in twin.machines[affected_machine_id].inspections
        if win_start <= ins.ts <= as_of_ts and ins.verdict == InspectionVerdict.DEFECT
    ]
    for eid in defect_eids[:10]:
        _add(eid)

    affected_anoms = [
        anom.event_id
        for anom in twin.machines[affected_machine_id].anomalies
        if win_start <= anom.ts <= as_of_ts
    ]
    for eid in affected_anoms[:8]:
        _add(eid)

    # Upstream anomalies that overlap the traced units' actual visit intervals.
    upstream_eids: list[str] = []
    for up_mid, intervals in upstream_visit_windows.items():
        if up_mid == affected_machine_id:
            continue
        for anom in twin.machines[up_mid].anomalies:
            if anom.ts > as_of_ts:
                continue
            if any(s <= anom.ts <= e for s, e in intervals):
                upstream_eids.append(anom.event_id)
    for eid in upstream_eids[:15]:
        _add(eid)

    # Include recent state_change events on affected_machine_id.
    sc_eids = [
        eid
        for ts_val, eid in twin.machines[affected_machine_id].state_change_events
        if win_start <= ts_val <= as_of_ts
    ]
    for eid in sc_eids[-5:]:
        _add(eid)

    return linked_ids[:max_events]


class IncidentBuilder:
    """Deterministic incident detector evaluating DOWN, defect rate, bottleneck shift, and OEE drop."""

    def __init__(self, line_config: LineConfig) -> None:
        self._line_config = line_config
        self._last_reported_bottleneck: str | None = None
        self._peak_rolling_oee: dict[str, float] = {}
        self._incident_seq = 0
        self._active_keys: dict[tuple[IncidentTrigger, str], str] = {}

    def restore(self, event_log: SqliteEventLog) -> None:
        """Restore incident identity and active-condition indexes from durable records."""
        self._active_keys.clear()
        self._incident_seq = 0
        for incident in event_log.list_incidents():
            try:
                self._incident_seq = max(
                    self._incident_seq, int(incident.incident_id.rsplit("-", 1)[1])
                )
            except (IndexError, ValueError):
                continue
            if incident.status in (IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED):
                self._active_keys[(incident.trigger, incident.affected_machine_id)] = (
                    incident.incident_id
                )

    def _next_incident_id(self) -> str:
        self._incident_seq += 1
        return f"INC-{self._incident_seq:06d}"

    def evaluate(
        self,
        twin: TwinState,
        event_log: SqliteEventLog,
        *,
        as_of_ts: int | None = None,
    ) -> list[IncidentRecord]:
        """Evaluate current twin metrics/bottleneck and open or update incidents deterministically."""
        eval_ts = (
            as_of_ts
            if as_of_ts is not None
            else (twin.last_event_ts if twin.last_event_ts is not None else 0)
        )
        if eval_ts <= 0 or twin.total_events_applied == 0:
            return []

        state = twin.build_line_state_response(as_of_ts=eval_ts)
        metrics = compute_metrics_response(twin, self._line_config, as_of_ts=eval_ts)
        bn = compute_bottleneck_response(twin, self._line_config, as_of_ts=eval_ts)

        opened_or_updated: list[IncidentRecord] = []
        active_conditions: set[tuple[IncidentTrigger, str]] = set()

        # 1. Machine DOWN trigger.
        for m_snap in state.machines:
            if m_snap.state == MachineState.DOWN:
                key = (IncidentTrigger.MACHINE_DOWN, m_snap.machine_id)
                active_conditions.add(key)
                machine_index = next(
                    idx
                    for idx, machine in enumerate(self._line_config.ordered_machines())
                    if machine.id == m_snap.machine_id
                )
                upstream_blocked = [
                    machine.machine_id
                    for machine in state.machines[:machine_index]
                    if machine.state == MachineState.BLOCKED
                ]
                blocked_summary = (
                    f" Upstream machines blocked by this condition: {', '.join(upstream_blocked)}."
                    if upstream_blocked
                    else ""
                )
                inc = self._open_or_update(
                    twin=twin,
                    event_log=event_log,
                    trigger=IncidentTrigger.MACHINE_DOWN,
                    affected_machine_id=m_snap.machine_id,
                    ts=eval_ts,
                    title=f"{m_snap.machine_id} entered DOWN state",
                    summary=(
                        f"Machine {m_snap.machine_id} is DOWN (observed state transition)."
                        f"{blocked_summary}"
                    ),
                    include_exposure=False,
                    suggested_change=WhatIfChange(
                        machine_id=m_snap.machine_id, cycle_time_scale=0.9
                    ),
                )
                opened_or_updated.append(inc)

        # 2. Defect rate exceeded trigger (on inspection-enabled stations).
        defect_limit = self._line_config.incidents.defect_rate_limit
        for mm in metrics.rolling_5m.machines:
            m_cfg = next(m for m in self._line_config.machines if m.id == mm.machine_id)
            if not m_cfg.inspection_enabled:
                continue
            key = (IncidentTrigger.DEFECT_RATE_EXCEEDED, mm.machine_id)
            already_open = key in self._active_keys
            exceeded = (
                mm.total_count >= 5
                and mm.defect_count >= 2
                and (mm.defect_count / mm.total_count) > defect_limit
            )
            if exceeded:
                active_conditions.add(key)
                defect_rate = mm.defect_count / mm.total_count
                existing_inc = (
                    event_log.get_incident(self._active_keys[key]) if already_open else None
                )
                inc = self._open_or_update(
                    twin=twin,
                    event_log=event_log,
                    trigger=IncidentTrigger.DEFECT_RATE_EXCEEDED,
                    affected_machine_id=mm.machine_id,
                    ts=eval_ts,
                    title=(
                        existing_inc.title
                        if existing_inc is not None and not exceeded
                        else f"{mm.machine_id} defect rate {defect_rate:.1%} exceeded {defect_limit:.1%} limit"
                    ),
                    summary=(
                        existing_inc.summary.split(" Strongest upstream association:")[0]
                        if existing_inc is not None and not exceeded
                        else (
                            f"Observed {mm.defect_count}/{mm.total_count} defective units at "
                            f"{mm.machine_id} over the rolling 5-minute window."
                        )
                    ),
                    include_exposure=True,
                    suggested_change=None,
                )
                opened_or_updated.append(inc)

        line_has_downed_machine = any(m.state == MachineState.DOWN for m in state.machines)
        # A line-down incident already groups the downstream outage and its upstream effects.
        if line_has_downed_machine and bn.status == BottleneckStatus.VERDICT:
            self._last_reported_bottleneck = bn.reported_bottleneck_machine_id
        elif (
            bn.status == BottleneckStatus.VERDICT and bn.reported_bottleneck_machine_id is not None
        ):
            if (
                self._last_reported_bottleneck is not None
                and bn.reported_bottleneck_machine_id != self._last_reported_bottleneck
            ):
                prev_bn = self._last_reported_bottleneck
                cur_bn = bn.reported_bottleneck_machine_id
                inc = self._open_or_update(
                    twin=twin,
                    event_log=event_log,
                    trigger=IncidentTrigger.BOTTLENECK_CHANGED,
                    affected_machine_id=cur_bn,
                    ts=eval_ts,
                    title=f"Bottleneck shifted from {prev_bn} to {cur_bn}",
                    summary=(
                        f"Persisted bottleneck changed from {prev_bn} to {cur_bn} "
                        f"(agreement={bn.agreement})."
                    ),
                    include_exposure=False,
                    suggested_change=WhatIfChange(machine_id=cur_bn, cycle_time_scale=0.9),
                )
                opened_or_updated.append(inc)
            self._last_reported_bottleneck = bn.reported_bottleneck_machine_id

        # 4. Sharp OEE drop trigger.
        drop_thresh = self._line_config.incidents.oee_drop_threshold
        for mm in metrics.rolling_5m.machines:
            if mm.oee is None or mm.planned_time_ms < 20_000:
                continue
            machine_state = next(m.state for m in state.machines if m.machine_id == mm.machine_id)
            if machine_state in (MachineState.BLOCKED, MachineState.DOWN):
                continue
            prev_peak = self._peak_rolling_oee.get(mm.machine_id)
            if prev_peak is None:
                self._peak_rolling_oee[mm.machine_id] = mm.oee
            else:
                if (prev_peak - mm.oee) >= drop_thresh:
                    active_conditions.add((IncidentTrigger.SHARP_OEE_DROP, mm.machine_id))
                    inc = self._open_or_update(
                        twin=twin,
                        event_log=event_log,
                        trigger=IncidentTrigger.SHARP_OEE_DROP,
                        affected_machine_id=mm.machine_id,
                        ts=eval_ts,
                        title=f"{mm.machine_id} OEE dropped sharply ({prev_peak:.1%} -> {mm.oee:.1%})",
                        summary=(
                            f"{mm.machine_id} rolling OEE fell by {(prev_peak - mm.oee):.1%} "
                            f"(threshold {drop_thresh:.1%})."
                        ),
                        include_exposure=False,
                        suggested_change=WhatIfChange(
                            machine_id=mm.machine_id, cycle_time_scale=0.9
                        ),
                    )
                    opened_or_updated.append(inc)
                else:
                    self._peak_rolling_oee[mm.machine_id] = max(prev_peak, mm.oee)

        for key, incident_id in list(self._active_keys.items()):
            if key in active_conditions or key[0] == IncidentTrigger.BOTTLENECK_CHANGED:
                continue
            existing = event_log.get_incident(incident_id)
            if existing is None:
                self._active_keys.pop(key, None)
                continue
            resolved = existing.model_copy(
                update={"status": IncidentStatus.RESOLVED, "updated_ts": eval_ts}
            )
            event_log.upsert_incident(resolved)
            self._active_keys.pop(key, None)
            opened_or_updated.append(resolved)

        return opened_or_updated

    def _open_or_update(
        self,
        *,
        twin: TwinState,
        event_log: SqliteEventLog,
        trigger: IncidentTrigger,
        affected_machine_id: str,
        ts: int,
        title: str,
        summary: str,
        include_exposure: bool,
        suggested_change: WhatIfChange | None,
    ) -> IncidentRecord:
        key = (trigger, affected_machine_id)
        existing_id = self._active_keys.get(key)
        existing = event_log.get_incident(existing_id) if existing_id else None

        incident_id = existing.incident_id if existing is not None else self._next_incident_id()
        opened_ts = existing.opened_ts if existing is not None else ts
        self._active_keys[key] = incident_id

        evidence_ids = collect_genealogy_linked_events(
            twin,
            self._line_config,
            affected_machine_id=affected_machine_id,
            as_of_ts=ts,
        )
        exposures = (
            compare_exposure(
                twin,
                self._line_config,
                affected_machine_id=affected_machine_id,
                as_of_ts=ts,
            )
            if include_exposure
            else []
        )

        # Preserve existing decisions and simulated what-if notes if already computed.
        existing_rec_decisions = (
            {r.recommendation_id: r.latest_decision for r in existing.recommendations}
            if existing is not None
            else {}
        )
        existing_whatifs = (
            {r.recommendation_id: r.what_if_effect for r in existing.recommendations}
            if existing is not None
            else {}
        )
        recommendations = self._build_recommendations(
            twin=twin,
            incident_id=incident_id,
            trigger=trigger,
            affected_machine_id=affected_machine_id,
            exposures=exposures,
            suggested_change=suggested_change,
            as_of_ts=ts,
            existing_decisions=existing_rec_decisions,
            existing_whatifs=existing_whatifs,
        )

        # Enrich summary with strongest positive upstream association (never "cause").
        positive_exps = [
            e
            for e in exposures
            if not e.insufficient_evidence
            and e.exposed_defect_rate is not None
            and e.unexposed_defect_rate is not None
            and e.exposed_defects > 0
            and e.exposed_defect_rate > e.unexposed_defect_rate + 0.05
            and e.upstream_machine_id != affected_machine_id
        ]
        enriched_summary = summary
        if positive_exps:
            strongest = max(
                positive_exps,
                key=lambda e: (e.exposed_defect_rate or 0.0) - (e.unexposed_defect_rate or 0.0),
            )
            enriched_summary = (
                f"{summary} Strongest upstream association: "
                f"{strongest.upstream_machine_id} {strongest.anomaly_signal} "
                f"({strongest.exposed_defects}/{strongest.exposed_total} exposed vs "
                f"{strongest.unexposed_defects}/{strongest.unexposed_total} unexposed)."
            )

        record = IncidentRecord(
            incident_id=incident_id,
            trigger=trigger,
            status=existing.status if existing is not None else IncidentStatus.OPEN,
            opened_ts=opened_ts,
            updated_ts=ts,
            affected_machine_id=affected_machine_id,
            title=title,
            summary=enriched_summary,
            evidence_event_ids=evidence_ids,
            exposure_comparisons=exposures,
            recommendations=recommendations,
            llm_explanation=existing.llm_explanation if existing is not None else None,
            llm_status=existing.llm_status if existing is not None else "pending",
        )
        event_log.upsert_incident(record)
        return record

    def _build_recommendations(
        self,
        *,
        twin: TwinState,
        incident_id: str,
        trigger: IncidentTrigger,
        affected_machine_id: str,
        exposures: list[ExposureComparison],
        suggested_change: WhatIfChange | None,
        as_of_ts: int,
        existing_decisions: dict[str, Any],
        existing_whatifs: dict[str, str | None] | None = None,
    ) -> list[RecommendationItem]:
        recs: list[RecommendationItem] = []

        rec_id = f"REC-{incident_id}-1"
        whatif_note: str | None = (
            existing_whatifs.get(rec_id) if existing_whatifs is not None else None
        )
        if suggested_change is not None and whatif_note is None:
            sim_res = run_what_if(
                twin,
                self._line_config,
                WhatIfRequest(
                    horizon_minutes=15.0,
                    replications=3,
                    seed=42,
                    changes=[suggested_change],
                ),
                as_of_ts=as_of_ts,
            )
            whatif_note = f"Simulated delta: {sim_res.delta_throughput_per_hour:+.1f} units/hr"

        positive_upstream = [
            e
            for e in exposures
            if not e.insufficient_evidence
            and e.exposed_defect_rate is not None
            and e.unexposed_defect_rate is not None
            and e.exposed_defects > 0
            and e.exposed_defect_rate > e.unexposed_defect_rate + 0.05
            and e.upstream_machine_id != affected_machine_id
        ]

        if positive_upstream:
            top = max(
                positive_upstream,
                key=lambda e: (e.exposed_defect_rate or 0.0) - (e.unexposed_defect_rate or 0.0),
            )
            recs.append(
                RecommendationItem(
                    recommendation_id=rec_id,
                    incident_id=incident_id,
                    action=(
                        f"Inspect {top.upstream_machine_id} {top.anomaly_signal} "
                        f"(associated with {top.exposed_defects}/{top.exposed_total} defects at {affected_machine_id})"
                    ),
                    priority="high",
                    what_if_effect=whatif_note,
                    source="deterministic",
                    provenance=ProvenanceTag.RECOMMENDATION,
                    latest_decision=existing_decisions.get(rec_id),
                )
            )
        else:
            action_text = (
                f"Inspect {affected_machine_id} for local fault or tooling drift"
                if trigger == IncidentTrigger.DEFECT_RATE_EXCEEDED
                else f"Inspect {affected_machine_id} ({trigger.value})"
            )
            recs.append(
                RecommendationItem(
                    recommendation_id=rec_id,
                    incident_id=incident_id,
                    action=action_text,
                    priority="high"
                    if trigger
                    in (IncidentTrigger.MACHINE_DOWN, IncidentTrigger.DEFECT_RATE_EXCEEDED)
                    else "medium",
                    what_if_effect=whatif_note,
                    source="deterministic",
                    provenance=ProvenanceTag.RECOMMENDATION,
                    latest_decision=existing_decisions.get(rec_id),
                )
            )

        return recs
