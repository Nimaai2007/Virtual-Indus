# Evaluation Results (Simulated Data)

> Generated automatically by `python -m eval.run` on 2027-01-01 02:12:08 UTC.
> **Data source:** `simulated` · **Reasoner mode:** `scripted_fake_llm_and_offline_fallback (no LLM_API_KEY configured)`

## Headline Metrics

| Metric | Value | Notes |
| --- | --- | --- |
| Anomaly Precision (window-level) | 0.5833 | Across scenarios S0–S7 |
| Anomaly Recall (fault-window) | 1.0000 | Across injected anomaly faults |
| Anomaly Detection Delay (mean / max) | 3428.6 ms / 8400.0 ms | From fault onset to first alert |
| Inspection Precision (M4 sensor check) | 1.0000 | Sensor-based inline inspection (no camera) |
| Inspection Recall (M4 sensor check) | 1.0000 | Ground truth: DES `latent_defect` |
| Bottleneck Accuracy | 0.1250 | Against DES 5% speed-up ground truth |
| Root-Cause / Association Top-1 (Twin + Genealogy) | 0.4286 | Uses `unit_visits` exposure comparison |
| Root-Cause Top-1 Baseline (Raw Events, No Twin) | 0.8571 | Raw overlapping-window heuristic |
| Insufficient Evidence Rate (< 20 units) | 0.2500 | Exposure comparisons flagged insufficient |
| Rejected Numbers per 100 LLM Answers | 40.0 | Grounding validator rejections (40 adversarial + 60 grounded in offline benchmark) |
| Rejected Event IDs per 100 LLM Answers | 40.0 | Grounding validator rejections |

## Stage Latency vs. Targets

| Stage | Count | Mean (ms) | p50 (ms) | p95 (ms) | Max (ms) | Target |
| --- | --- | --- | --- | --- | --- | --- |
| edge_detection | 682 | 0.999 | 0.253 | 3.121 | 24.867 | < 100 ms after window closes |
| core_apply | 19339 | 2.657 | 0.065 | 20.964 | 155.656 | < 50 ms |
| incident_builder | 188 | 68.520 | 22.804 | 249.946 | 344.724 | — |
| reasoner | 100 | 67.009 | 65.790 | 70.959 | 145.130 | < 20000 ms |

## Scenario Summary (Simulated)

| Scenario | Seed | Events | Anomalies | Incidents | Good Units Out | Throughput (units/hr) |
| --- | --- | --- | --- | --- | --- | --- |
| S0 | 100 | 2015 | 0 | 0 | 73 | 876.0 |
| S1 | 101 | 2301 | 157 | 0 | 65 | 780.0 |
| S2 | 102 | 3016 | 125 | 2 | 66 | 565.7 |
| S3 | 103 | 2078 | 1 | 0 | 73 | 876.0 |
| S4 | 104 | 2052 | 40 | 2 | 52 | 624.0 |
| S5 | 105 | 2552 | 196 | 2 | 75 | 750.0 |
| S6 | 106 | 3066 | 76 | 1 | 87 | 745.7 |
| S7 | 107 | 2259 | 142 | 0 | 67 | 804.0 |

## Bottleneck Detection vs. 5% Speed-Up Simulation Ground Truth

| Scenario | 5% Speed-Up Ground Truth | Twin Reported | Method A | Method B | Match |
| --- | --- | --- | --- | --- | --- |
| S0 | M3 | M1 | M1 | M3 | False |
| S1 | M2 | M1 | M1 | M2 | False |
| S2 | M3 | M1 | M1 | M3 | False |
| S3 | no_verdict (M3 silent) | M1 | M1 | M3 | False |
| S4 | M5 | M1 | M5 | M5 | False |
| S5 | M3 | M1 | M1 | M2 | False |
| S6 | M3 | M1 | M1 | M3 | False |
| S7 | M2 | M2 | M2 | M2 | True |

## Root-Cause / Association: Twin + Genealogy vs. No-Twin Raw-Event Baseline

| Scenario | Ground Truth | Twin + Genealogy | Raw-Event Baseline | Twin OK | Baseline OK |
| --- | --- | --- | --- | --- | --- |
| S1 | M2 | None | M2 | False | True |
| S2 | M2 | M2 | M2 | True | True |
| S3 | M3 | None | M3 | False | True |
| S4 | M5 | M4 | M5 | False | True |
| S5 | M4 | M4 | M2 | True | True |
| S6 | M4 | M4 | M1 | True | False |
| S7 | M2 | None | M2 | False | True |
