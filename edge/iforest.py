"""Isolation Forest implemented from scratch in NumPy (Liu, Ting, Zhou 2008)."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from contracts import EdgeSettings, MachineConfig

from .features import RollingWindowFeatureBuffer, compute_signal_features

_EULER_GAMMA = 0.5772156649015329


def _c_factor(n: int) -> float:
    """Average path length of unsuccessful search in a BST of size n."""
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    harmonic = math.log(n - 1) + _EULER_GAMMA
    return 2.0 * harmonic - (2.0 * (n - 1) / n)


@dataclass
class _IsoNode:
    size: int
    split_feature: int = -1
    split_value: float = 0.0
    left: _IsoNode | None = None
    right: _IsoNode | None = None

    @property
    def is_leaf(self) -> bool:
        return self.left is None or self.right is None


def _build_tree(
    X: NDArray[np.float64],
    depth: int,
    max_depth: int,
    rng: np.random.Generator,
) -> _IsoNode:
    n_samples, n_features = X.shape
    if depth >= max_depth or n_samples <= 1:
        return _IsoNode(size=n_samples)

    mins = X.min(axis=0)
    maxs = X.max(axis=0)
    valid_features = np.nonzero((maxs - mins) > 1e-12)[0]
    if valid_features.size == 0:
        return _IsoNode(size=n_samples)

    feat_idx = int(rng.choice(valid_features))
    lo = float(mins[feat_idx])
    hi = float(maxs[feat_idx])
    split_val = float(rng.uniform(lo, hi))

    left_mask = X[:, feat_idx] < split_val
    # Guard against degenerate split where all samples fall on one side.
    if not np.any(left_mask) or np.all(left_mask):
        return _IsoNode(size=n_samples)

    return _IsoNode(
        size=n_samples,
        split_feature=feat_idx,
        split_value=split_val,
        left=_build_tree(X[left_mask], depth + 1, max_depth, rng),
        right=_build_tree(X[~left_mask], depth + 1, max_depth, rng),
    )


def _path_lengths_batch(
    node: _IsoNode,
    X: NDArray[np.float64],
    depth: int,
    out: NDArray[np.float64],
    indices: NDArray[np.intp],
) -> None:
    if indices.size == 0:
        return
    if node.is_leaf:
        out[indices] = float(depth) + _c_factor(node.size)
        return
    assert node.left is not None and node.right is not None
    go_left = X[indices, node.split_feature] < node.split_value
    _path_lengths_batch(node.left, X, depth + 1, out, indices[go_left])
    _path_lengths_batch(node.right, X, depth + 1, out, indices[~go_left])


def _flatten_tree(
    root: _IsoNode,
) -> tuple[tuple[int, ...], tuple[float, ...], tuple[int, ...], tuple[int, ...]]:
    """Compile a recursive _IsoNode tree into flat arrays for zero-allocation inference."""
    feats: list[int] = []
    vals: list[float] = []
    lefts: list[int] = []
    rights: list[int] = []

    def _visit(node: _IsoNode, depth: int) -> int:
        idx = len(feats)
        if node.is_leaf:
            feats.append(-1)
            vals.append(float(depth) + _c_factor(node.size))
            lefts.append(-1)
            rights.append(-1)
            return idx
        assert node.left is not None and node.right is not None
        feats.append(node.split_feature)
        vals.append(node.split_value)
        lefts.append(0)
        rights.append(0)
        lefts[idx] = _visit(node.left, depth + 1)
        rights[idx] = _visit(node.right, depth + 1)
        return idx

    _visit(root, 0)
    return (tuple(feats), tuple(vals), tuple(lefts), tuple(rights))


class NumpyIsolationForest:
    """Pure NumPy Isolation Forest supporting fit, anomaly scoring, and prediction."""

    def __init__(
        self,
        *,
        n_estimators: int = 100,
        max_samples: int = 256,
        contamination: float = 0.05,
        seed: int = 42,
    ) -> None:
        if n_estimators <= 0:
            raise ValueError("n_estimators must be positive.")
        if max_samples <= 1:
            raise ValueError("max_samples must be > 1.")
        if not (0.0 < contamination < 0.5):
            raise ValueError("contamination must be in (0, 0.5).")
        self.n_estimators = n_estimators
        self.max_samples = max_samples
        self.contamination = contamination
        self.seed = seed

        self._trees: list[_IsoNode] = []
        self._flat_trees: list[
            tuple[tuple[int, ...], tuple[float, ...], tuple[int, ...], tuple[int, ...]]
        ] = []
        self._sample_size: int = 0
        self._n_features: int = 0
        self._feature_mean: NDArray[np.float64] | None = None
        self._feature_scale: NDArray[np.float64] | None = None
        self.baseline_score_: float = 0.45
        self.threshold_: float = 0.6

    @property
    def is_fitted(self) -> bool:
        return bool(self._trees)

    def fit(self, X: NDArray[np.float64]) -> NumpyIsolationForest:
        """Fit isolation trees on `(n_samples, n_features)` array."""
        arr = np.asarray(X, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[0] < 2:
            raise ValueError("X must be a 2D array with at least 2 samples.")
        if not np.all(np.isfinite(arr)):
            raise ValueError("Training array X must contain only finite values.")

        n_samples, n_features = arr.shape
        self._n_features = n_features
        self._feature_mean = np.mean(arr, axis=0)
        std = np.std(arr, axis=0)
        self._feature_scale = np.where(std > 1e-9, std, 1.0)
        X_scaled = (arr - self._feature_mean) / self._feature_scale

        psi = min(self.max_samples, n_samples)
        self._sample_size = psi
        max_depth = max(1, int(math.ceil(math.log2(psi))))
        rng = np.random.Generator(np.random.PCG64(self.seed))

        self._trees = []
        self._flat_trees = []
        for _ in range(self.n_estimators):
            replace = n_samples < psi
            idx = rng.choice(n_samples, size=psi, replace=replace)
            tree = _build_tree(X_scaled[idx], 0, max_depth, rng)
            self._trees.append(tree)
            self._flat_trees.append(_flatten_tree(tree))

        train_scores = self.score_samples(arr)
        self.baseline_score_ = float(np.mean(train_scores))
        self.threshold_ = float(np.quantile(train_scores, 1.0 - self.contamination))
        return self

    def score_samples(self, X: NDArray[np.float64]) -> NDArray[np.float64]:
        """Compute Liu et al. anomaly score in (0, 1]; higher means more anomalous."""
        if not self._trees or self._feature_mean is None or self._feature_scale is None:
            raise RuntimeError("NumpyIsolationForest must be fitted before scoring.")
        arr = np.asarray(X, dtype=np.float64)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        if arr.shape[1] != self._n_features:
            raise ValueError(f"Expected {self._n_features} features, got {arr.shape[1]}.")
        if not np.all(np.isfinite(arr)):
            raise ValueError("Input X contains non-finite values.")

        X_scaled = (arr - self._feature_mean) / self._feature_scale
        n = X_scaled.shape[0]
        c_psi = _c_factor(self._sample_size)
        if c_psi <= 0.0:
            return np.full(n, 0.5, dtype=np.float64)

        flat_trees = self._flat_trees
        if flat_trees and n <= 1024:
            inv_n_trees = 1.0 / float(len(flat_trees))
            out_scores = [0.0] * n
            rows = X_scaled.tolist()
            for r_i, row in enumerate(rows):
                depth_sum = 0.0
                for feats, vals, lefts, rights in flat_trees:
                    node_idx = 0
                    while True:
                        feat = feats[node_idx]
                        if feat < 0:
                            depth_sum += vals[node_idx]
                            break
                        node_idx = (
                            lefts[node_idx] if row[feat] < vals[node_idx] else rights[node_idx]
                        )
                out_scores[r_i] = math.pow(2.0, -(depth_sum * inv_n_trees) / c_psi)
            return np.asarray(out_scores, dtype=np.float64)

        total_depth_arr = np.zeros(n, dtype=np.float64)
        all_idx = np.arange(n, dtype=np.intp)
        buf = np.empty(n, dtype=np.float64)

        for tree in self._trees:
            _path_lengths_batch(tree, X_scaled, 0, buf, all_idx)
            total_depth_arr += buf

        avg_depth = total_depth_arr / float(len(self._trees))
        scores: NDArray[np.float64] = np.power(2.0, -avg_depth / c_psi)
        return scores

    def decision_function(self, X: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return signed margin `(threshold_ - score)` matching scikit-learn convention (< 0 = anomaly)."""
        return self.threshold_ - self.score_samples(X)

    def predict(self, X: NDArray[np.float64]) -> NDArray[np.int64]:
        """Return -1 for anomalies (`score >= threshold_`) and +1 for inliers."""
        scores = self.score_samples(X)
        return np.where(scores >= self.threshold_, -1, 1).astype(np.int64)


_CALIBRATE_LOCK = threading.Lock()


class MachineIsolationDetector:
    """Per-machine rolling window Isolation Forest anomaly detector."""

    def __init__(
        self,
        machine_config: MachineConfig,
        edge_settings: EdgeSettings,
        *,
        sample_interval_ms: int = 100,
        slide_ms: int = 1000,
        debounce_windows: int = 2,
        seed: int = 9001,
    ) -> None:
        self._machine = machine_config
        self._edge = edge_settings
        self._slide_ms = slide_ms
        self._debounce_windows = debounce_windows
        self._buffer = RollingWindowFeatureBuffer(
            machine_config,
            window_ms=edge_settings.window_ms,
            min_samples=max(8, int(edge_settings.window_ms / max(1, sample_interval_ms) * 0.9)),
        )
        with _CALIBRATE_LOCK:
            self._forest = self._calibrate_healthy_forest(
                machine_config=machine_config,
                window_ms=edge_settings.window_ms,
                sample_interval_ms=sample_interval_ms,
                contamination=min(edge_settings.iforest_contamination, 0.01),
                seed=seed,
            )
        self._last_eval_ts: int | None = None
        self._last_emit_ts: int | None = None
        self._active = False
        self._set_streak = 0
        self._clear_streak = 0

    @property
    def forest(self) -> NumpyIsolationForest:
        return self._forest

    @staticmethod
    def _calibrate_healthy_forest(
        *,
        machine_config: MachineConfig,
        window_ms: int,
        sample_interval_ms: int,
        contamination: float,
        seed: int,
    ) -> NumpyIsolationForest:
        """Synthesize purely nominal Gaussian calibration windows from LineConfig (Rule 6 safe)."""
        rng = np.random.Generator(np.random.PCG64(seed))
        n_windows = 240
        n_samples_per_win = max(10, int(window_ms / max(1, sample_interval_ms)))
        timestamps = [i * sample_interval_ms for i in range(n_samples_per_win)]

        rows: list[list[float]] = []
        for _ in range(n_windows):
            vec: list[float] = []
            for sensor in machine_config.sensors:
                std = max(sensor.noise_std, 1e-4)
                vals = rng.normal(loc=sensor.nominal, scale=std, size=n_samples_per_win).tolist()
                stats = compute_signal_features(timestamps, vals)
                vec.extend(stats.as_tuple())
            rows.append(vec)

        X_train = np.asarray(rows, dtype=np.float64)
        forest = NumpyIsolationForest(
            n_estimators=100,
            max_samples=256,
            contamination=contamination,
            seed=seed,
        ).fit(X_train)
        # Add calibration margin above purely Gaussian baseline max to keep S0 quiet.
        train_max = float(np.max(forest.score_samples(X_train)))
        forest.threshold_ = max(forest.threshold_, min(0.78, train_max + 0.04))
        return forest

    def reset_window(self) -> None:
        self._buffer.reset()
        self._set_streak = 0
        self._clear_streak = 0
        self._active = False
        self._last_emit_ts = None

    def observe(
        self,
        *,
        ts: int,
        sensors: dict[str, float | None] | Any,
        is_producing: bool,
    ) -> tuple[bool, float, float] | None:
        """Update feature buffer while PRODUCING; return `(triggered, score, threshold)` if evaluated."""
        if not is_producing:
            self.reset_window()
            return None

        self._buffer.push(ts, sensors)
        if self._last_eval_ts is not None and (ts - self._last_eval_ts) < self._slide_ms:
            return None

        vec = self._buffer.extract_vector()
        if vec is None:
            return None

        self._last_eval_ts = ts
        score = float(self._forest.score_samples(vec)[0])
        threshold = self._forest.threshold_

        if not self._active:
            if score >= threshold:
                self._set_streak += 1
                if self._set_streak >= self._debounce_windows:
                    self._active = True
                    self._clear_streak = 0
                    self._last_emit_ts = ts
                    return (True, score, threshold)
            else:
                self._set_streak = 0
        else:
            if score < threshold * 0.92:
                self._clear_streak += 1
                if self._clear_streak >= self._debounce_windows:
                    self._active = False
                    self._set_streak = 0
                    self._clear_streak = 0
                    self._last_emit_ts = None
            else:
                self._clear_streak = 0
                if (
                    score >= threshold
                    and self._last_emit_ts is not None
                    and (ts - self._last_emit_ts) >= self._edge.window_ms
                ):
                    self._last_emit_ts = ts
                    return (True, score, threshold)
        return (False, score, threshold)
