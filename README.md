# Virtual-Indus v2 — Hierarchical Multi-Agent Digital Twin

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

The broker persists QoS 1 messages for the core subscriber and queues up to 250,000 while it is offline (enough for an eight-hour shift at roughly seven events per second). `/health` reports `degraded` while the subscriber is disconnected, its loop has stopped, or per-boot event sequence gaps are detected. The live plant service always uses real-time pacing; `--loop` continues timestamps across scenario repetitions and keeps emitted unit IDs unique.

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

Generated by `python -m eval.run` across scenarios `S0`–`S7`, three seeds per scenario, and four evenly spaced checkpoints. Evaluation sends edge events through MQTT and the core lateness pipeline; a Mosquitto broker must be available at `localhost:1883` or selected with `--mqtt-host` and `--mqtt-port`. The raw-event baseline uses the same configured LLM as the reasoner and is reported as `not run` when no provider is configured.

- **Anomaly Precision / Recall:** `0.8571` / `1.0000` (mean detection delay `2125 ms`, max `5600 ms`)
- **M4 Sensor Inspection Precision / Recall:** `0.9865` / `1.0000`
- **Bottleneck Accuracy (vs. DES 5% speed-up ground truth):** `0.6146`
- **Root-Cause / Association Top-1 (Twin + Genealogy):** `0.8571`; the same-LLM raw-event baseline was `not run` without a configured provider
- **Insufficient Evidence Rate (`< 20` units):** `0.2500`
- **Buffer consistency:** zero inconsistent buffers across all evaluated scenario/seed runs, including S4's single downstream jam incident per run.

These are measured results, not tuned targets; full per-seed tables and methodology are in [docs/results.md](docs/results.md). The scripted validator rejection mix is covered by unit tests, not presented as an operational benchmark.

## License

MIT License — see [LICENSE](LICENSE).
