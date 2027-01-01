# Virtual-Works v2 — Hierarchical Multi-Agent Digital Twin

> **Simulated data notice:** All default scenarios (`S0`–`S7`), numeric thresholds in `config/line.yaml` (`is_placeholder: true`), and benchmark outputs in `docs/results.md` use simulated telemetry (`data_source: "simulated"`).

A hierarchical multi-agent digital twin for a five-machine serial manufacturing line (`M1`–`M5`) separated by finite buffers (`B1`–`B4`). Local edge agents convert raw machine telemetry into validated structured events over MQTT (QoS 1 with local SQLite outboxes), a deterministic twin core reconstructs line state, OEE losses, two-method bottlenecks, unit genealogy, What-If counterfactuals, and association-based incidents, an asynchronous LLM reasoner explains incidents strictly from verified tool outputs, and a React/TypeScript operator dashboard streams live state.

No agent orchestration frameworks (LangChain, LangGraph, CrewAI) are used; state machines, rules, Isolation Forest (NumPy), metrics, bottleneck detection, DES simulator, incident builder, and LLM tool loop are implemented directly in this repository.

## Design Rules

1. **LLM boundary:** The LLM never computes a metric, picks a bottleneck, or controls a machine.
2. **Edge autonomy:** Edge agents keep running and buffering events to local SQLite outboxes (`WAL`) when the core or LLM is offline.
3. **Explicit uncertainty:** Missing sensor data or three missed 1 s heartbeats put a machine in `UNKNOWN` (`stale: true`), never healthy and never zero.
4. **Observation-only events:** Edge agents emit physical observations and co-occurring signal tags without `"cause"` fields.
5. **Pure twin state:** Core twin state, metrics, bottlenecks, and unit genealogy are pure functions of the `(ts, machine_id, seq)`-ordered SQLite event log with snapshot checkpoints.
6. **Hidden fault schedules:** Ground-truth fault schedules are visible only to `plant` and `eval`, never to `edge`, `core`, or `reasoner`.

## Architecture & Repository Layout

```text
config/line.yaml       # Line topology, buffers B1-B4, M1-M5 sensors, breaks, thresholds (placeholders)
scenarios/*.yaml       # Seeded fault scenarios S0-S7 + ground-truth evaluator labels
contracts/             # Pydantic v2 models, JSON Schema export, generated TS types
plant/                 # Seeded discrete-event simulator (SerialLineDES) + physical sensor waveforms
edge/                  # State machine, threshold/EWMA rules, NumPy Isolation Forest, SQLite outbox, MQTT publisher
core/                  # FastAPI ingest, WAL event log + replay, metrics, Method A/B bottleneck, What-If, incidents
reasoner/              # Async LLM adapter (OpenAI-compatible / Gemini), read-only tools, grounding validator
web/                   # React 19 + TypeScript + Vite operator dashboard
eval/                  # End-to-end simulation & benchmark harness writing docs/results.md
mosquitto/             # Eclipse Mosquitto broker config (QoS 1)
tests/                 # pytest suite across contracts, plant, edge, core, iforest, incidents/what-if, reasoner, eval
```

> **Note on M4 Inline Inspection:** All stations `M1`–`M5` use physical sensors (`motor_temp_c`, `pressure_bar`, `vibration_mms`, `spindle_current_a`); M4 inline inspection (`inspection_enabled: true`, `inspection_signal: "spindle_current_a"`, `image_ref: null`) detects quality anomalies from physical spindle-load signatures rather than camera images.

## Quick Start (Docker Compose)

Starts all 10 services (`broker`, `core`, `edge-m1`–`edge-m5`, `plant`, `web`, `reasoner`):

```bash
docker compose up --build
```

- Dashboard (`web`): <http://localhost:3000>
- Core API (`core`): <http://localhost:8000>
- Reasoner API (`reasoner`): <http://localhost:8001>
- MQTT Broker (`broker`): `localhost:1883`

### LLM Reasoner Configuration

The `reasoner` service runs cleanly offline with no API key configured (falling back to deterministic grounded templates while leaving line tracking, OEE, bottlenecks, What-If, and operator decisions unaffected). To enable a live model:

- `LLM_PROVIDER`: `openai` (default) or `gemini` (set `none`/`off` or `LLM_DISABLED=true` to disable explicitly)
- `LLM_MODEL`: model identifier (e.g., `gpt-4o-mini` or `gemini-2.5-flash`)
- `LLM_API_KEY`: provider API key
- `LLM_BASE_URL`: optional base URL override (defaults to `https://api.openai.com/v1` or `https://generativelanguage.googleapis.com/v1beta`)

## Local Development & Verification

### Python (3.12)

```bash
python -m pip install -r requirements.txt
ruff check .
ruff format --check .
mypy contracts plant edge core reasoner eval tests
python -m contracts.export_schemas
pytest -v
```

### Individual Components

```bash
python -m plant.simulator --scenario scenarios/s0_healthy.yaml
python -m edge.runner --machine-id M1
python -m core
python -m reasoner
python -m eval.run
```

### Web Dashboard (`web/`)

```bash
cd web
npm ci
npm run typecheck
npm run test
npm run build
```

## Core & Reasoner HTTP/WebSocket Endpoints

- `GET /state`, `GET /metrics`, `GET /bottleneck`
- `GET /events`, `GET /unit-visits`, `GET /trace-units`, `GET /compare-exposure`
- `GET /incidents`, `GET /incidents/{id}`, `POST /incidents/{id}/explanation`
- `POST /what-if`
- `POST /ask`
- `POST /recommendations/{id}/decision` (`approve | reject | defer` + note; records operator decision only, never actuates hardware)
- `WS /stream`

## Simulated Evaluation Summary (`docs/results.md`)

Generated directly by `python -m eval.run` across scenarios `S0`–`S7` with offline scripted-LLM fallback (no live `LLM_API_KEY`):

- **Anomaly Precision / Recall (window-level):** `1.0000` / `1.0000` (mean delay `2100.0 ms`, max `4600.0 ms`)
- **M4 Sensor Inspection Precision / Recall:** `1.0000` / `1.0000`
- **Bottleneck Accuracy (vs. DES 5% speed-up ground truth):** `0.8750` (7/8 scenarios; `S5` concurrent slowdown + downstream jam separates Method A/B `M2` from full-interval `M3` recovery sensitivity)
- **Root-Cause / Association Top-1 (`Twin + Genealogy` vs. Raw-Event Baseline):** `1.0000` vs. `0.7143`
- **Insufficient Evidence Rate (`< 20` units):** `0.2500`
- **Validator Rejections per 100 Offline Benchmark Answers (40 adversarial + 60 grounded):** `40.0` numbers rejected, `40.0` unknown IDs rejected
- **Observed Latencies:** Edge detection mean `0.830 ms` (`p95 2.963 ms`), Core apply mean `2.527 ms` (`p95 20.118 ms`, `max 164.223 ms` on WAL checkpoint flushes), Reasoner mean `102.998 ms` (`p95 113.982 ms`).

Full scenario tables and methodology details are in [docs/results.md](docs/results.md).

## License

MIT License — see [LICENSE](LICENSE).
