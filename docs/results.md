# Evaluation Results (Simulated Data)

> Generated automatically by `python -m eval.run` on 2027-01-01 06:48:19 UTC.
> **Data source:** `simulated` · **Reasoner mode:** `not run`

## Headline Metrics

| Metric | Value | Notes |
| --- | --- | --- |
| Anomaly Precision (window-level) | 0.8571 | Across scenarios S0–S7 |
| Anomaly Recall (fault-window) | 1.0000 | Across injected anomaly faults |
| Anomaly Detection Delay (mean / max) | 2125.0 ms / 5600.0 ms | From fault onset to first alert |
| Inspection Precision (M4 sensor check) | 0.9865 | Sensor-based inline inspection (no camera) |
| Inspection Recall (M4 sensor check) | 1.0000 | Ground truth: DES `latent_defect` |
| Bottleneck Accuracy | 0.6146 | Against DES 5% speed-up ground truth |
| Root-Cause / Association Top-1 (Twin + Genealogy) | 0.8571 | Uses `unit_visits` exposure comparison |
| Root-Cause Top-1 Baseline (Same LLM, Raw Events) | not run | No configured LLM run |
| Insufficient Evidence Rate (< 20 units) | 0.2500 | Exposure comparisons flagged insufficient |

## Stage Latency vs. Targets

| Stage | Count | Mean (ms) | p50 (ms) | p95 (ms) | Max (ms) | Target |
| --- | --- | --- | --- | --- | --- | --- |
| edge_detection | 2263 | 2.267 | 0.641 | 10.455 | 69.276 | < 100 ms after window closes |
| core_apply | 67732 | 1.546 | 0.845 | 4.986 | 99.676 | < 50 ms |
| incident_builder | 552 | 65.412 | 11.522 | 262.046 | 490.823 | — |
| reasoner | 0 | 0.000 | 0.000 | 0.000 | 0.000 | < 20000 ms |

## Scenario Summary (Simulated)

| Scenario | Seed | Events | Anomalies | Incidents | Downstream Incidents | Inconsistent Buffers | Good Units Out | Throughput (units/hr) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S0 | 100 | 2385 | 0 | 0 | 0 | 0 | 73 | 876.0 |
| S0 | 101 | 2439 | 0 | 0 | 0 | 0 | 72 | 864.0 |
| S0 | 102 | 2443 | 0 | 0 | 0 | 0 | 73 | 876.0 |
| S1 | 101 | 2662 | 188 | 2 | 0 | 0 | 65 | 780.0 |
| S1 | 102 | 2636 | 184 | 2 | 0 | 0 | 66 | 792.0 |
| S1 | 103 | 2659 | 185 | 2 | 0 | 0 | 66 | 792.0 |
| S2 | 102 | 3533 | 125 | 2 | 0 | 0 | 66 | 565.7 |
| S2 | 103 | 3595 | 122 | 2 | 0 | 0 | 67 | 574.3 |
| S2 | 104 | 3549 | 121 | 2 | 0 | 0 | 70 | 600.0 |
| S3 | 103 | 2451 | 0 | 0 | 0 | 0 | 73 | 876.0 |
| S3 | 104 | 2441 | 0 | 0 | 0 | 0 | 73 | 876.0 |
| S3 | 105 | 2413 | 0 | 0 | 0 | 0 | 73 | 876.0 |
| S4 | 104 | 2364 | 40 | 5 | 1 | 0 | 52 | 624.0 |
| S4 | 105 | 2354 | 40 | 5 | 1 | 0 | 52 | 624.0 |
| S4 | 106 | 2350 | 40 | 5 | 1 | 0 | 52 | 624.0 |
| S5 | 105 | 2960 | 209 | 4 | 0 | 0 | 75 | 750.0 |
| S5 | 106 | 2965 | 213 | 7 | 0 | 0 | 74 | 740.0 |
| S5 | 107 | 2957 | 213 | 6 | 0 | 0 | 75 | 750.0 |
| S6 | 106 | 3577 | 76 | 2 | 0 | 0 | 87 | 745.7 |
| S6 | 107 | 3528 | 75 | 2 | 0 | 0 | 86 | 737.1 |
| S6 | 108 | 3490 | 77 | 2 | 0 | 0 | 86 | 737.1 |
| S7 | 107 | 2605 | 150 | 1 | 0 | 0 | 67 | 804.0 |
| S7 | 108 | 2616 | 151 | 2 | 0 | 0 | 67 | 804.0 |
| S7 | 109 | 2608 | 155 | 1 | 0 | 0 | 67 | 804.0 |

## Bottleneck Detection vs. 5% Speed-Up Simulation Ground Truth

| Scenario | Seed | Checkpoint (ms) | 5% Speed-Up Ground Truth | Twin Reported | Method A | Method B | Match |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S0 | 100 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S0 | 100 | 1767225750000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 100 | 1767225825000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 100 | 1767225900000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 101 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S0 | 101 | 1767225750000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 101 | 1767225825000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 101 | 1767225900000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 102 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S0 | 102 | 1767225750000 | no_verdict | M3 | no_verdict | M3 | False |
| S0 | 102 | 1767225825000 | M3 | M3 | no_verdict | M3 | True |
| S0 | 102 | 1767225900000 | M3 | M3 | no_verdict | M3 | True |
| S1 | 101 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S1 | 101 | 1767225750000 | M2 | no_verdict | M2 | M2 | False |
| S1 | 101 | 1767225825000 | M2 | M2 | M2 | M2 | True |
| S1 | 101 | 1767225900000 | M2 | M2 | M2 | M2 | True |
| S1 | 102 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S1 | 102 | 1767225750000 | M2 | no_verdict | M2 | M2 | False |
| S1 | 102 | 1767225825000 | M2 | M2 | M2 | M2 | True |
| S1 | 102 | 1767225900000 | M2 | M2 | M2 | M2 | True |
| S1 | 103 | 1767225675000 | M5 | M3 | no_verdict | M3 | False |
| S1 | 103 | 1767225750000 | M2 | M2 | no_verdict | M2 | True |
| S1 | 103 | 1767225825000 | M2 | M2 | M2 | M2 | True |
| S1 | 103 | 1767225900000 | M2 | M2 | M2 | M2 | True |
| S2 | 102 | 1767225705000 | M5 | M3 | no_verdict | M3 | False |
| S2 | 102 | 1767225810000 | M1 | M3 | no_verdict | M3 | False |
| S2 | 102 | 1767225915000 | M3 | M3 | no_verdict | M3 | True |
| S2 | 102 | 1767226020000 | M3 | M3 | no_verdict | M3 | True |
| S2 | 103 | 1767225705000 | M5 | M3 | no_verdict | M3 | False |
| S2 | 103 | 1767225810000 | M2 | M3 | no_verdict | M3 | False |
| S2 | 103 | 1767225915000 | M3 | M3 | no_verdict | M3 | True |
| S2 | 103 | 1767226020000 | M3 | M3 | no_verdict | M3 | True |
| S2 | 104 | 1767225705000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S2 | 104 | 1767225810000 | M3 | M3 | no_verdict | M3 | True |
| S2 | 104 | 1767225915000 | M3 | M3 | no_verdict | M3 | True |
| S2 | 104 | 1767226020000 | M3 | M3 | no_verdict | M3 | True |
| S3 | 103 | 1767225675000 | no_verdict | no_verdict | no_verdict | no_verdict | True |
| S3 | 103 | 1767225750000 | no_verdict | no_verdict | no_verdict | no_verdict | True |
| S3 | 103 | 1767225825000 | M3 | M3 | no_verdict | M3 | True |
| S3 | 103 | 1767225900000 | M3 | M3 | no_verdict | M3 | True |
| S3 | 104 | 1767225675000 | no_verdict | no_verdict | no_verdict | no_verdict | True |
| S3 | 104 | 1767225750000 | no_verdict | no_verdict | no_verdict | no_verdict | True |
| S3 | 104 | 1767225825000 | M3 | M3 | no_verdict | M3 | True |
| S3 | 104 | 1767225900000 | M3 | M3 | no_verdict | M3 | True |
| S3 | 105 | 1767225675000 | no_verdict | no_verdict | no_verdict | no_verdict | True |
| S3 | 105 | 1767225750000 | no_verdict | no_verdict | no_verdict | no_verdict | True |
| S3 | 105 | 1767225825000 | M3 | M3 | no_verdict | M3 | True |
| S3 | 105 | 1767225900000 | M3 | M3 | no_verdict | M3 | True |
| S4 | 104 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S4 | 104 | 1767225750000 | M5 | no_verdict | M5 | M5 | False |
| S4 | 104 | 1767225825000 | M5 | M5 | M5 | M5 | True |
| S4 | 104 | 1767225900000 | M5 | M5 | M5 | M5 | True |
| S4 | 105 | 1767225675000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S4 | 105 | 1767225750000 | M5 | no_verdict | M5 | M5 | False |
| S4 | 105 | 1767225825000 | M5 | M5 | M5 | M5 | True |
| S4 | 105 | 1767225900000 | M5 | M5 | M5 | M5 | True |
| S4 | 106 | 1767225675000 | M5 | M3 | no_verdict | M3 | False |
| S4 | 106 | 1767225750000 | M5 | no_verdict | M5 | M5 | False |
| S4 | 106 | 1767225825000 | M5 | M5 | M5 | M5 | True |
| S4 | 106 | 1767225900000 | M5 | M5 | M5 | M5 | True |
| S5 | 105 | 1767225690000 | M5 | no_verdict | no_verdict | no_verdict | False |
| S5 | 105 | 1767225780000 | no_verdict | no_verdict | M2 | M4 | True |
| S5 | 105 | 1767225870000 | M3 | M2 | M2 | M4 | False |
| S5 | 105 | 1767225960000 | M3 | M2 | M2 | M4 | False |
| S5 | 106 | 1767225690000 | M5 | M3 | no_verdict | M3 | False |
| S5 | 106 | 1767225780000 | no_verdict | no_verdict | M2 | M4 | True |
| S5 | 106 | 1767225870000 | M3 | M4 | M4 | M4 | False |
| S5 | 106 | 1767225960000 | M3 | M4 | M4 | M4 | False |
| S5 | 107 | 1767225690000 | M5 | M3 | no_verdict | M3 | False |
| S5 | 107 | 1767225780000 | M3 | no_verdict | M2 | M4 | False |
| S5 | 107 | 1767225870000 | M1 | M2 | M2 | M4 | False |
| S5 | 107 | 1767225960000 | M5 | M2 | M2 | M4 | False |
| S6 | 106 | 1767225705000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 106 | 1767225810000 | no_verdict | M3 | no_verdict | M3 | False |
| S6 | 106 | 1767225915000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 106 | 1767226020000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 107 | 1767225705000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 107 | 1767225810000 | M5 | M3 | no_verdict | M3 | False |
| S6 | 107 | 1767225915000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 107 | 1767226020000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 108 | 1767225705000 | M1 | M3 | no_verdict | M3 | False |
| S6 | 108 | 1767225810000 | M5 | M3 | no_verdict | M3 | False |
| S6 | 108 | 1767225915000 | M3 | M3 | no_verdict | M3 | True |
| S6 | 108 | 1767226020000 | M3 | M3 | no_verdict | M3 | True |
| S7 | 107 | 1767225675000 | M5 | M3 | no_verdict | M3 | False |
| S7 | 107 | 1767225750000 | M2 | M2 | no_verdict | M2 | True |
| S7 | 107 | 1767225825000 | M2 | M2 | M2 | M2 | True |
| S7 | 107 | 1767225900000 | M2 | M2 | M2 | M2 | True |
| S7 | 108 | 1767225675000 | M5 | M3 | no_verdict | M3 | False |
| S7 | 108 | 1767225750000 | M2 | M2 | no_verdict | M2 | True |
| S7 | 108 | 1767225825000 | M2 | M2 | M2 | M2 | True |
| S7 | 108 | 1767225900000 | M2 | M2 | M2 | M2 | True |
| S7 | 109 | 1767225675000 | M5 | M3 | no_verdict | M3 | False |
| S7 | 109 | 1767225750000 | M2 | M2 | no_verdict | M2 | True |
| S7 | 109 | 1767225825000 | M2 | M2 | M2 | M2 | True |
| S7 | 109 | 1767225900000 | M2 | M2 | M2 | M2 | True |

## Root-Cause / Association: Twin + Genealogy vs. Same-LLM Raw-Event Baseline

| Scenario | Seed | Ground Truth | Twin + Genealogy | Same LLM, Raw Events | Twin OK | Baseline OK |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | 101 | M2 | M2 | not run | True | not run |
| S1 | 102 | M2 | M2 | not run | True | not run |
| S1 | 103 | M2 | M2 | not run | True | not run |
| S2 | 102 | M2 | M2 | not run | True | not run |
| S2 | 103 | M2 | M2 | not run | True | not run |
| S2 | 104 | M2 | M2 | not run | True | not run |
| S3 | 103 | M3 | None | not run | False | not run |
| S3 | 104 | M3 | None | not run | False | not run |
| S3 | 105 | M3 | None | not run | False | not run |
| S4 | 104 | M5 | M5 | not run | True | not run |
| S4 | 105 | M5 | M5 | not run | True | not run |
| S4 | 106 | M5 | M5 | not run | True | not run |
| S5 | 105 | M4 | M4 | not run | True | not run |
| S5 | 106 | M4 | M4 | not run | True | not run |
| S5 | 107 | M4 | M4 | not run | True | not run |
| S6 | 106 | M4 | M4 | not run | True | not run |
| S6 | 107 | M4 | M4 | not run | True | not run |
| S6 | 108 | M4 | M4 | not run | True | not run |
| S7 | 107 | M2 | M2 | not run | True | not run |
| S7 | 108 | M2 | M2 | not run | True | not run |
| S7 | 109 | M2 | M2 | not run | True | not run |
