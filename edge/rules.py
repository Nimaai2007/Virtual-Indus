"""Threshold rules (hysteresis + debounce), EWMA drift, and data quality checks."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from contracts import (
    AnomalyPayload,
    DataQualityPayload,
    DataQualityProblem,
    EdgeSettings,
    InspectionPayload,
    InspectionVerdict,
    MachineConfig,
    SensorConfig,
)
from plant.telemetry import CompletedCycleSignal


def _signal_tag(signal_name: str, direction: str) -> str:
    """Return canonical co-occurring tag name without asserting causation."""
    base = signal_name
    for suffix in ("_c", "_bar", "_mms", "_a", "_ms"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return f"{base}_{direction}"


@dataclass
class _SensorTracker:
    config: SensorConfig
    ewma_mean: float
    ewma_var: float
    sample_count: int = 0
    last_valid_ts: int | None = None
    missing_since_ts: int | None = None
    missing_active: bool = False
    out_of_range_active: bool = False
    last_non_null_value: float | None = None
    stuck_since_ts: int | None = None
    stuck_active: bool = False
    high_active: bool = False
    high_set_streak: int = 0
    high_clear_streak: int = 0
    high_last_emit_ts: int | None = None
    low_active: bool = False
    low_set_streak: int = 0
    low_clear_streak: int = 0
    low_last_emit_ts: int | None = None
    drift_active: bool = False
    drift_direction: str | None = None
    drift_set_streak: int = 0
    drift_clear_streak: int = 0
    drift_last_emit_ts: int | None = None


@dataclass(frozen=True)
class RuleEvaluationResult:
    """Structured payloads generated from one tick of sensor observations."""

    anomalies: list[AnomalyPayload]
    data_quality: list[DataQualityPayload]
    critical_sensors_missing: bool


class RuleEngine:
    """Per-machine deterministic detector combining quality checks, thresholds, and EWMA."""

    def __init__(self, machine_config: MachineConfig, edge_settings: EdgeSettings) -> None:
        self._machine = machine_config
        self._edge = edge_settings
        self._trackers: dict[str, _SensorTracker] = {
            s.name: _SensorTracker(
                config=s,
                ewma_mean=s.nominal,
                ewma_var=max(s.noise_std**2, 1e-4),
            )
            for s in machine_config.sensors
        }
        self._cycle_ewma_ms = machine_config.nominal_cycle_ms
        self._cycle_warmup_count = 0

    def active_co_occurring_flags(self) -> list[str]:
        """Return currently active co-occurring physical signal flags."""
        flags: set[str] = set()
        for tracker in self._trackers.values():
            name = tracker.config.name
            if tracker.high_active:
                flags.add(_signal_tag(name, "high"))
            if tracker.low_active:
                flags.add(_signal_tag(name, "low"))
            if tracker.drift_active and tracker.drift_direction is not None:
                flags.add(_signal_tag(name, tracker.drift_direction))
        return sorted(flags)

    def process_sensors(self, ts: int, sensors: Mapping[str, float | None]) -> RuleEvaluationResult:
        """Evaluate raw sensor samples at timestamp `ts`."""
        anomalies: list[AnomalyPayload] = []
        quality_events: list[DataQualityPayload] = []

        # Process missing / out-of-range / stuck / threshold / EWMA for every configured sensor.
        for name, tracker in self._trackers.items():
            if name not in sensors:
                # Sensor not scheduled at this sample rate; check missing timeout cleanly.
                ref_ts = (
                    tracker.last_valid_ts
                    if tracker.last_valid_ts is not None
                    else tracker.missing_since_ts
                )
                if ref_ts is None:
                    tracker.missing_since_ts = ts
                elif (
                    not tracker.missing_active
                    and (ts - ref_ts) >= tracker.config.thresholds.missing_timeout_ms
                ):
                    tracker.missing_active = True
                    quality_events.append(
                        DataQualityPayload(signal=name, problem=DataQualityProblem.MISSING)
                    )
                continue

            raw_val = sensors[name]
            th = tracker.config.thresholds

            # 1. Missing sensor value (Rule 3: never treat missing as 0).
            if raw_val is None:
                if tracker.missing_since_ts is None:
                    tracker.missing_since_ts = ts
                if (
                    not tracker.missing_active
                    and (ts - tracker.missing_since_ts) >= th.missing_timeout_ms
                ):
                    tracker.missing_active = True
                    quality_events.append(
                        DataQualityPayload(signal=name, problem=DataQualityProblem.MISSING)
                    )
                continue

            # Valid non-null sample arrived -> reset missing state.
            was_missing = tracker.missing_active
            tracker.missing_since_ts = None
            tracker.missing_active = False
            tracker.last_valid_ts = ts
            if was_missing:
                quality_events.append(
                    DataQualityPayload(signal=name, problem=DataQualityProblem.RECOVERED)
                )

            # 2. Out-of-range check.
            if (
                not math.isfinite(raw_val)
                or raw_val < th.out_of_range_min
                or raw_val > th.out_of_range_max
            ):
                if not tracker.out_of_range_active:
                    tracker.out_of_range_active = True
                    quality_events.append(
                        DataQualityPayload(signal=name, problem=DataQualityProblem.OUT_OF_RANGE)
                    )
                continue
            tracker.out_of_range_active = False

            # 3. Stuck sensor check.
            if (
                tracker.last_non_null_value is not None
                and abs(raw_val - tracker.last_non_null_value) <= 1e-9
            ):
                if tracker.stuck_since_ts is None:
                    tracker.stuck_since_ts = ts
                elif (
                    not tracker.stuck_active and (ts - tracker.stuck_since_ts) >= th.stuck_window_ms
                ):
                    tracker.stuck_active = True
                    quality_events.append(
                        DataQualityPayload(signal=name, problem=DataQualityProblem.STUCK)
                    )
            else:
                tracker.stuck_since_ts = ts
                tracker.stuck_active = False
            tracker.last_non_null_value = raw_val

            # 4. Threshold rules with hysteresis + debounce.
            self._update_high_threshold(tracker, ts, raw_val, anomalies)
            self._update_low_threshold(tracker, ts, raw_val, anomalies)

            # 5. EWMA drift baseline (updates baseline only on normal observations).
            self._update_ewma(tracker, ts, raw_val, anomalies)

        all_missing = bool(self._trackers) and all(
            t.missing_active for t in self._trackers.values()
        )
        return RuleEvaluationResult(
            anomalies=anomalies,
            data_quality=quality_events,
            critical_sensors_missing=all_missing,
        )

    def process_completed_cycle(
        self, cycle: CompletedCycleSignal, *, inspection_value: float | None = None
    ) -> tuple[AnomalyPayload | None, InspectionPayload | None]:
        """Check cycle delay against EWMA cycle baseline and run sensor-based inspection."""
        anomaly: AnomalyPayload | None = None
        baseline = max(self._cycle_ewma_ms, self._machine.nominal_cycle_ms)
        ratio = cycle.cycle_ms / max(baseline, 1.0)
        if ratio >= self._machine.cycle_delay_ratio:
            co_occ = self.active_co_occurring_flags()
            anomaly = AnomalyPayload(
                kind="cycle_delay",
                signal="cycle_ms",
                value=round(cycle.cycle_ms, 3),
                baseline=round(baseline, 3),
                score=round(ratio, 4),
                threshold=self._machine.cycle_delay_ratio,
                window_ms=self._edge.window_ms,
                co_occurring=co_occ,
            )
        else:
            alpha = 0.15
            self._cycle_ewma_ms = (1.0 - alpha) * self._cycle_ewma_ms + alpha * cycle.cycle_ms
            self._cycle_warmup_count += 1

        inspection: InspectionPayload | None = None
        if (
            self._machine.inspection_enabled
            and self._machine.inspection_signal is not None
            and inspection_value is not None
        ):
            sig_cfg = self._trackers[self._machine.inspection_signal].config
            val = inspection_value
            th = sig_cfg.thresholds
            is_defect = val >= th.high_set or val <= th.low_set
            upper_span = max(1e-6, abs(th.high_set - sig_cfg.nominal))
            lower_span = max(1e-6, abs(sig_cfg.nominal - th.low_set))
            span = upper_span if val >= sig_cfg.nominal else lower_span
            raw_score = abs(val - sig_cfg.nominal) / (span * 1.35)
            norm_score = round(min(1.0, max(0.0, raw_score)), 4)
            inspection = InspectionPayload(
                unit_id=cycle.unit_id,
                verdict=InspectionVerdict.DEFECT if is_defect else InspectionVerdict.OK,
                score=norm_score,
                image_ref=None,
            )

        return anomaly, inspection

    def _update_high_threshold(
        self,
        tracker: _SensorTracker,
        ts: int,
        value: float,
        anomalies: list[AnomalyPayload],
    ) -> None:
        th = tracker.config.thresholds
        if not tracker.high_active:
            if value >= th.high_set:
                tracker.high_set_streak += 1
                if tracker.high_set_streak >= th.debounce_samples:
                    tracker.high_active = True
                    tracker.high_clear_streak = 0
                    tracker.high_last_emit_ts = ts
                    anomalies.append(
                        AnomalyPayload(
                            kind="threshold_high",
                            signal=tracker.config.name,
                            value=round(value, 4),
                            baseline=round(tracker.ewma_mean, 4),
                            score=round(value - th.high_set, 4),
                            threshold=th.high_set,
                            window_ms=self._edge.window_ms,
                            co_occurring=self.active_co_occurring_flags(),
                        )
                    )
            else:
                tracker.high_set_streak = 0
        else:
            if value <= th.high_clear:
                tracker.high_clear_streak += 1
                if tracker.high_clear_streak >= th.debounce_samples:
                    tracker.high_active = False
                    tracker.high_set_streak = 0
                    tracker.high_clear_streak = 0
                    tracker.high_last_emit_ts = None
            else:
                tracker.high_clear_streak = 0
                if (
                    value >= th.high_set
                    and tracker.high_last_emit_ts is not None
                    and (ts - tracker.high_last_emit_ts) >= self._edge.window_ms
                ):
                    tracker.high_last_emit_ts = ts
                    anomalies.append(
                        AnomalyPayload(
                            kind="threshold_high",
                            signal=tracker.config.name,
                            value=round(value, 4),
                            baseline=round(tracker.ewma_mean, 4),
                            score=round(value - th.high_set, 4),
                            threshold=th.high_set,
                            window_ms=self._edge.window_ms,
                            co_occurring=self.active_co_occurring_flags(),
                        )
                    )

    def _update_low_threshold(
        self,
        tracker: _SensorTracker,
        ts: int,
        value: float,
        anomalies: list[AnomalyPayload],
    ) -> None:
        th = tracker.config.thresholds
        if not tracker.low_active:
            if value <= th.low_set:
                tracker.low_set_streak += 1
                if tracker.low_set_streak >= th.debounce_samples:
                    tracker.low_active = True
                    tracker.low_clear_streak = 0
                    tracker.low_last_emit_ts = ts
                    anomalies.append(
                        AnomalyPayload(
                            kind="threshold_low",
                            signal=tracker.config.name,
                            value=round(value, 4),
                            baseline=round(tracker.ewma_mean, 4),
                            score=round(th.low_set - value, 4),
                            threshold=th.low_set,
                            window_ms=self._edge.window_ms,
                            co_occurring=self.active_co_occurring_flags(),
                        )
                    )
            else:
                tracker.low_set_streak = 0
        else:
            if value >= th.low_clear:
                tracker.low_clear_streak += 1
                if tracker.low_clear_streak >= th.debounce_samples:
                    tracker.low_active = False
                    tracker.low_set_streak = 0
                    tracker.low_clear_streak = 0
                    tracker.low_last_emit_ts = None
            else:
                tracker.low_clear_streak = 0
                if (
                    value <= th.low_set
                    and tracker.low_last_emit_ts is not None
                    and (ts - tracker.low_last_emit_ts) >= self._edge.window_ms
                ):
                    tracker.low_last_emit_ts = ts
                    anomalies.append(
                        AnomalyPayload(
                            kind="threshold_low",
                            signal=tracker.config.name,
                            value=round(value, 4),
                            baseline=round(tracker.ewma_mean, 4),
                            score=round(th.low_set - value, 4),
                            threshold=th.low_set,
                            window_ms=self._edge.window_ms,
                            co_occurring=self.active_co_occurring_flags(),
                        )
                    )

    def _update_ewma(
        self,
        tracker: _SensorTracker,
        ts: int,
        value: float,
        anomalies: list[AnomalyPayload],
    ) -> None:
        # Ignore idle current shifts on spindle_current_a outside active thresholds;
        # use nominal noise_std floor so healthy variance never collapses to zero.
        th = tracker.config.thresholds
        tracker.sample_count += 1
        std = math.sqrt(max(tracker.ewma_var, tracker.config.noise_std**2, 1e-4))
        z_score = abs(value - tracker.ewma_mean) / std

        # Skip baseline adaptation during high/low threshold states or idle steps on spindle_current_a.
        if tracker.config.name == "spindle_current_a" and value < tracker.config.nominal * 0.55:
            return

        if tracker.sample_count > 10:
            signed_z = (value - tracker.ewma_mean) / std
            if not tracker.drift_active:
                if z_score >= th.ewma_z_threshold:
                    tracker.drift_set_streak += 1
                    drift_debounce = max(th.debounce_samples, 5)
                    if tracker.drift_set_streak >= drift_debounce:
                        tracker.drift_active = True
                        tracker.drift_direction = "high" if value >= tracker.ewma_mean else "low"
                        tracker.drift_clear_streak = 0
                        tracker.drift_last_emit_ts = ts
                        anomalies.append(
                            AnomalyPayload(
                                kind="ewma_drift",
                                signal=tracker.config.name,
                                value=round(value, 4),
                                baseline=round(tracker.ewma_mean, 4),
                                score=round(z_score, 4),
                                threshold=th.ewma_z_threshold,
                                window_ms=self._edge.window_ms,
                                co_occurring=self.active_co_occurring_flags(),
                            )
                        )
                else:
                    tracker.drift_set_streak = 0
            else:
                nominal_z = abs(value - tracker.config.nominal) / std
                recovered = (
                    (tracker.drift_direction == "high" and signed_z <= th.ewma_z_threshold * 0.6)
                    or (tracker.drift_direction == "low" and signed_z >= -th.ewma_z_threshold * 0.6)
                    or nominal_z <= th.ewma_z_threshold * 0.5
                )
                if recovered:
                    tracker.drift_clear_streak += 1
                    if tracker.drift_clear_streak >= th.debounce_samples:
                        tracker.drift_active = False
                        tracker.drift_direction = None
                        tracker.drift_set_streak = 0
                        tracker.drift_clear_streak = 0
                        tracker.drift_last_emit_ts = None
                        if nominal_z <= th.ewma_z_threshold * 0.5:
                            tracker.ewma_mean = value
                else:
                    tracker.drift_clear_streak = 0
                    if (
                        z_score >= th.ewma_z_threshold
                        and tracker.drift_last_emit_ts is not None
                        and (ts - tracker.drift_last_emit_ts) >= self._edge.window_ms
                    ):
                        tracker.drift_last_emit_ts = ts
                        anomalies.append(
                            AnomalyPayload(
                                kind="ewma_drift",
                                signal=tracker.config.name,
                                value=round(value, 4),
                                baseline=round(tracker.ewma_mean, 4),
                                score=round(z_score, 4),
                                threshold=th.ewma_z_threshold,
                                window_ms=self._edge.window_ms,
                                co_occurring=self.active_co_occurring_flags(),
                            )
                        )

        # Freeze EWMA adaptation outside stationary near-nominal bounds so slow ramps
        # cannot pull baseline and cause spurious post-fault alerts.
        nominal_z_update = abs(value - tracker.config.nominal) / std
        if (
            not tracker.drift_active
            and not tracker.high_active
            and not tracker.low_active
            and tracker.drift_set_streak == 0
            and tracker.high_set_streak == 0
            and tracker.low_set_streak == 0
            and z_score < 2.0
            and nominal_z_update < 1.75
        ):
            alpha = min(th.ewma_alpha, 0.01)
            diff = value - tracker.ewma_mean
            tracker.ewma_mean = (1.0 - alpha) * tracker.ewma_mean + alpha * value
            tracker.ewma_var = max(
                tracker.config.noise_std**2,
                (1.0 - alpha) * tracker.ewma_var + alpha * (diff * diff),
            )
