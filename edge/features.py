"""Rolling time-window signal feature extraction in NumPy (mean, RMS, peak, kurtosis, slope)."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from contracts import MachineConfig

FEATURE_NAMES: tuple[str, ...] = ("mean", "rms", "peak", "kurtosis", "slope")


@dataclass(frozen=True)
class SignalWindowStats:
    """Five summary features computed over one signal's finite samples."""

    mean: float
    rms: float
    peak: float
    kurtosis: float
    slope: float

    def as_tuple(self) -> tuple[float, float, float, float, float]:
        return (self.mean, self.rms, self.peak, self.kurtosis, self.slope)


def compute_signal_features(
    timestamps_ms: Sequence[int] | NDArray[np.float64],
    values: Sequence[float] | NDArray[np.float64],
) -> SignalWindowStats:
    """Compute (mean, RMS, peak, excess kurtosis, OLS slope/sec)."""
    if not isinstance(values, np.ndarray) and not isinstance(timestamps_ms, np.ndarray):
        n = len(values)
        if n == 0 or len(timestamps_ms) != n:
            raise ValueError("timestamps_ms and values must be non-empty and equal length.")
        s = 0.0
        sq = 0.0
        peak = 0.0
        t0 = float(timestamps_ms[0])
        t_vals: list[float] = []
        ts_sum = 0.0
        vals_f: list[float] = []
        for idx in range(n):
            fv = float(values[idx])
            if not math.isfinite(fv):
                raise ValueError("Signal window contains non-finite values.")
            vals_f.append(fv)
            s += fv
            sq += fv * fv
            av = fv if fv >= 0.0 else -fv
            if av > peak:
                peak = av
            tf = (float(timestamps_ms[idx]) - t0) * 0.001
            t_vals.append(tf)
            ts_sum += tf

        mean = s / n
        rms = math.sqrt(sq / n)
        t_mean = ts_sum / n
        m2 = 0.0
        m4 = 0.0
        t_denom = 0.0
        cov = 0.0
        for idx in range(n):
            c = vals_f[idx] - mean
            c2 = c * c
            m2 += c2
            m4 += c2 * c2
            tc = t_vals[idx] - t_mean
            t_denom += tc * tc
            cov += tc * c
        var = m2 / n
        kurtosis = 0.0 if var < 1e-12 else (m4 / n) / (var * var) - 3.0
        slope = 0.0 if t_denom < 1e-12 else cov / t_denom
        return SignalWindowStats(
            mean=mean,
            rms=rms,
            peak=peak,
            kurtosis=kurtosis,
            slope=slope,
        )

    arr = np.asarray(values, dtype=np.float64)
    ts_arr = np.asarray(timestamps_ms, dtype=np.float64)
    if arr.size == 0 or ts_arr.size != arr.size:
        raise ValueError("timestamps_ms and values must be non-empty and equal length.")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Signal window contains non-finite values.")

    mean = float(np.mean(arr))
    rms = float(np.sqrt(np.mean(arr * arr)))
    peak = float(np.max(np.abs(arr)))

    centered = arr - mean
    var = float(np.mean(centered * centered))
    if var < 1e-12:
        kurtosis = 0.0
    else:
        fourth = float(np.mean((centered * centered) ** 2))
        kurtosis = float(fourth / (var * var) - 3.0)

    t_sec = (ts_arr - ts_arr[0]) / 1000.0
    t_centered = t_sec - float(np.mean(t_sec))
    t_denom = float(np.sum(t_centered * t_centered))
    slope = 0.0 if t_denom < 1e-12 else float(np.sum(t_centered * centered) / t_denom)

    return SignalWindowStats(
        mean=mean,
        rms=rms,
        peak=peak,
        kurtosis=kurtosis,
        slope=slope,
    )


class RollingWindowFeatureBuffer:
    """Maintains sliding `window_ms` samples per sensor and builds feature vectors."""

    def __init__(
        self,
        machine_config: MachineConfig,
        *,
        window_ms: int,
        min_samples: int = 8,
    ) -> None:
        self._machine_config = machine_config
        self._sensor_names = [s.name for s in machine_config.sensors]
        self._window_ms = window_ms
        self._min_samples = min_samples
        self._buffers: dict[str, deque[tuple[int, float]]] = {
            name: deque() for name in self._sensor_names
        }

    @property
    def feature_columns(self) -> list[str]:
        return [f"{sig}.{feat}" for sig in self._sensor_names for feat in FEATURE_NAMES]

    def reset(self) -> None:
        for buf in self._buffers.values():
            buf.clear()

    def push(self, ts: int, sensors: Mapping[str, float | None]) -> None:
        """Append valid finite sensor values and evict entries older than `window_ms`."""
        cutoff = ts - self._window_ms
        for name in self._sensor_names:
            buf = self._buffers[name]
            while buf and buf[0][0] < cutoff:
                buf.popleft()
            val = sensors.get(name)
            if val is not None:
                fv = float(val)
                if math.isfinite(fv):
                    buf.append((ts, fv))

    def extract_vector(self) -> NDArray[np.float64] | None:
        """Return 1D feature vector if all sensors have >= `min_samples`, else None."""
        feats: list[float] = []
        for name in self._sensor_names:
            buf = self._buffers[name]
            n = len(buf)
            if n < self._min_samples:
                return None
            s = 0.0
            sq = 0.0
            peak = 0.0
            t0 = float(buf[0][0])
            ts_sum = 0.0
            for t, fv in buf:
                s += fv
                sq += fv * fv
                av = fv if fv >= 0.0 else -fv
                if av > peak:
                    peak = av
                ts_sum += (float(t) - t0) * 0.001

            mean = s / n
            rms = math.sqrt(sq / n)
            t_mean = ts_sum / n
            m2 = 0.0
            m4 = 0.0
            t_denom = 0.0
            cov = 0.0
            for t, fv in buf:
                c = fv - mean
                c2 = c * c
                m2 += c2
                m4 += c2 * c2
                tc = (float(t) - t0) * 0.001 - t_mean
                t_denom += tc * tc
                cov += tc * c
            var = m2 / n
            kurtosis = 0.0 if var < 1e-12 else (m4 / n) / (var * var) - 3.0
            slope = 0.0 if t_denom < 1e-12 else cov / t_denom
            feats.extend((mean, rms, peak, kurtosis, slope))
        return np.asarray(feats, dtype=np.float64)
