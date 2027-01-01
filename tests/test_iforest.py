"""Phase 6 tests: window features, NumPy Isolation Forest vs scikit-learn, and EdgeAgent ML."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from sklearn.ensemble import IsolationForest as SklearnIsolationForest
from sklearn.metrics import roc_auc_score

from contracts import AnomalyEvent, DataSource, load_line_config, load_scenario_config
from edge import (
    EdgeAgent,
    MachineIsolationDetector,
    NumpyIsolationForest,
    RollingWindowFeatureBuffer,
    SqliteOutbox,
    compute_signal_features,
)
from plant import PlantSimulator

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def test_window_feature_extraction_math_and_missing_safety() -> None:
    # Linear signal x(t) = 2.0 * t + 10.0 over 0..4s (5 points) -> exact mean, rms, peak, slope.
    ts = [0, 1000, 2000, 3000, 4000]
    vals = [10.0, 12.0, 14.0, 16.0, 18.0]
    stats = compute_signal_features(ts, vals)

    assert stats.mean == pytest.approx(14.0)
    assert stats.rms == pytest.approx(np.sqrt(np.mean(np.square(vals))))
    assert stats.peak == pytest.approx(18.0)
    assert stats.slope == pytest.approx(2.0, abs=1e-9)

    # Constant signal must return 0.0 kurtosis and 0.0 slope (no NaN / ZeroDivisionError).
    const_stats = compute_signal_features(ts, [5.0, 5.0, 5.0, 5.0, 5.0])
    assert const_stats.kurtosis == 0.0
    assert const_stats.slope == 0.0

    # Missing/None values must never be coerced to 0.0 in RollingWindowFeatureBuffer.
    cfg = load_line_config(LINE_YAML)
    buf = RollingWindowFeatureBuffer(cfg.machines[0], window_ms=5000, min_samples=4)
    for t in (0, 100, 200, 300):
        buf.push(
            t,
            {
                "motor_temp_c": None,
                "pressure_bar": 6.2,
                "vibration_mms": 1.8,
                "spindle_current_a": 12.0,
            },
        )
    assert buf.extract_vector() is None


def test_numpy_isolation_forest_matches_sklearn_on_fixed_data() -> None:
    rng = np.random.Generator(np.random.PCG64(2027))
    X_train = rng.normal(loc=0.0, scale=1.0, size=(300, 6))
    X_inliers = rng.normal(loc=0.0, scale=1.0, size=(120, 6))
    X_outliers = rng.normal(loc=4.2, scale=1.1, size=(40, 6))
    X_test = np.vstack([X_inliers, X_outliers])
    y_true = np.array([0] * len(X_inliers) + [1] * len(X_outliers))

    np_if = NumpyIsolationForest(
        n_estimators=150, max_samples=256, contamination=0.05, seed=42
    ).fit(X_train)
    sk_if = SklearnIsolationForest(
        n_estimators=150, max_samples=256, contamination=0.05, random_state=42
    ).fit(X_train)

    np_scores = np_if.score_samples(X_test)
    # sklearn score_samples returns negative anomaly offset (lower = more anomalous); negate for comparison.
    sk_scores = -sk_if.score_samples(X_test)

    np_auc = roc_auc_score(y_true, np_scores)
    sk_auc = roc_auc_score(y_true, sk_scores)
    assert np_auc >= 0.98
    assert sk_auc >= 0.98
    assert abs(np_auc - sk_auc) <= 0.02

    corr = float(np.corrcoef(np_scores, sk_scores)[0, 1])
    assert corr >= 0.90

    np_preds = (np_if.predict(X_test) == -1).astype(int)
    sk_preds = (sk_if.predict(X_test) == -1).astype(int)
    agreement = float(np.mean(np_preds == sk_preds))
    assert agreement >= 0.94

    # Determinism check: identical seed produces bit-identical scores.
    np_if_2 = NumpyIsolationForest(
        n_estimators=150, max_samples=256, contamination=0.05, seed=42
    ).fit(X_train)
    assert np.array_equal(np_scores, np_if_2.score_samples(X_test))


def test_numpy_iforest_matches_sklearn_on_plant_window_features() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s0 = load_scenario_config(ROOT_DIR / "scenarios" / "s0_healthy.yaml")
    s1 = load_scenario_config(ROOT_DIR / "scenarios" / "s1_m2_overheat_slowdown.yaml")

    m2_cfg = next(m for m in line_cfg.machines if m.id == "M2")

    def extract_windows(scenario_cfg: object, start_min_offset_ms: int) -> np.ndarray:
        sim = PlantSimulator(line_cfg, scenario_cfg)  # type: ignore[arg-type]
        buf = RollingWindowFeatureBuffer(m2_cfg, window_ms=5000, min_samples=45)
        rows = []
        last_push = None
        for ts, samples in sim.iter_ticks():
            m2 = next(s for s in samples if s.machine_id == "M2")
            buf.push(ts, m2.sensors)
            if ts >= sim.start_ts + start_min_offset_ms and (
                last_push is None or ts - last_push >= 1000
            ):
                vec = buf.extract_vector()
                if vec is not None:
                    rows.append(vec)
                    last_push = ts
        return np.asarray(rows, dtype=np.float64)

    X_healthy = extract_windows(s0, 10_000)
    X_train = X_healthy[:140]
    X_val_healthy = X_healthy[140:240]
    X_fault = extract_windows(s1, 90_000)[:100]  # well inside M2 overheat fault

    X_eval = np.vstack([X_val_healthy, X_fault])
    y_eval = np.array([0] * len(X_val_healthy) + [1] * len(X_fault))

    np_if = NumpyIsolationForest(n_estimators=100, contamination=0.02, seed=7).fit(X_train)
    sk_if = SklearnIsolationForest(n_estimators=100, contamination=0.02, random_state=7).fit(
        X_train
    )

    np_auc = roc_auc_score(y_eval, np_if.score_samples(X_eval))
    sk_auc = roc_auc_score(y_eval, -sk_if.score_samples(X_eval))
    assert np_auc >= 0.99
    assert sk_auc >= 0.99

    # Detection latency after window closes must be well under 100 ms.
    t_start = time.perf_counter()
    _ = np_if.score_samples(X_eval[:1])
    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
    assert elapsed_ms < 25.0


def test_edge_agent_with_iforest_detects_s1_and_stays_quiet_on_s0(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)

    def run_m2(scenario_name: str) -> list[AnomalyEvent]:
        scenario = load_scenario_config(ROOT_DIR / "scenarios" / scenario_name)
        sim = PlantSimulator(line_cfg, scenario)
        ob = SqliteOutbox(tmp_path / f"{scenario.scenario_id}_m2.db")
        agent = EdgeAgent(
            machine_id="M2",
            line_config=line_cfg,
            outbox=ob,
            boot_id="boot-if-test",
            data_source=DataSource.SIMULATED,
            enable_iforest=True,
        )
        anoms: list[AnomalyEvent] = []
        try:
            for _, samples in sim.iter_ticks():
                m2 = next(s for s in samples if s.machine_id == "M2")
                for ev in agent.process_sample(m2):
                    if isinstance(ev, AnomalyEvent):
                        anoms.append(ev)
        finally:
            ob.close()
        return anoms

    s0_anoms = run_m2("s0_healthy.yaml")
    assert [a for a in s0_anoms if a.payload.kind == "isolation_forest"] == []

    s1_anoms = run_m2("s1_m2_overheat_slowdown.yaml")
    iforest_anoms = [a for a in s1_anoms if a.payload.kind == "isolation_forest"]
    assert len(iforest_anoms) >= 1
    assert iforest_anoms[0].payload.signal == "window_features"
    assert iforest_anoms[0].payload.score is not None
    assert iforest_anoms[0].payload.threshold is not None
    assert iforest_anoms[0].payload.score >= iforest_anoms[0].payload.threshold

    # Also ensure MachineIsolationDetector import works cleanly.
    assert MachineIsolationDetector is not None
