// AUTO-GENERATED FROM contracts/schemas/contracts.bundle.json.
// Do not edit manually; run `python -m contracts.export_schemas`.

export interface AnomalyEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: AnomalyPayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "anomaly";
}

export interface AnomalyPayload {
  baseline: number;
  co_occurring?: string[];
  kind: string;
  score?: number | null;
  signal: string;
  threshold?: number | null;
  value: number;
  window_ms?: number | null;
}

export interface AskRequest {
  incident_id?: string | null;
  question: string;
}

export interface AskResponse {
  answer?: ReasonerOutput | null;
  latency_ms?: number | null;
  question: string;
  rejected_reasons?: string[];
  status: "answered" | "fallback" | "offline";
  template_summary?: string | null;
}

export interface BottleneckArrow {
  from_blocked_share: number;
  from_machine_id: string;
  to_machine_id: string;
  to_starved_share: number;
}

export interface BottleneckMethodAResult {
  active_durations_ms?: Record<string, number>;
  bottleneck_machine_id?: string | null;
  momentary_shares?: Record<string, number>;
  reason?: string | null;
  shift_count?: number;
  status: BottleneckStatus;
}

export interface BottleneckMethodBResult {
  arrows?: BottleneckArrow[];
  blocked_shares?: Record<string, number>;
  bottleneck_machine_id?: string | null;
  candidate_scores?: Record<string, number>;
  reason?: string | null;
  starved_shares?: Record<string, number>;
  status: BottleneckStatus;
}

export interface BottleneckResponse {
  agreement?: boolean | null;
  as_of_ts: number;
  method_a: BottleneckMethodAResult;
  method_b: BottleneckMethodBResult;
  pending_candidate_machine_id?: string | null;
  pending_since_ts?: number | null;
  persistence_ms: number;
  provenance?: ProvenanceTag;
  reported_bottleneck_machine_id?: string | null;
  status: BottleneckStatus;
  window_ms: number;
}

export type BottleneckStatus = "verdict" | "no_verdict";

export interface BufferConfig {
  capacity: number;
  downstream_machine_id: string;
  id: string;
  initial_level: number;
  transfer_time_ms: number;
  upstream_machine_id: string;
}

export interface BufferSnapshot {
  buffer_id: string;
  capacity: number;
  downstream_machine_id: string;
  fill_ratio: number;
  inconsistent?: boolean;
  level: number;
  upstream_machine_id: string;
}

export interface ClockSkewAlert {
  event_id: string;
  ingest_ts: number;
  machine_id: string;
  machine_ts: number;
  skew_ms: number;
}

export type ConfidenceLevel = "low" | "medium" | "high";

export interface CoreSettings {
  bottleneck_persistence_ms?: number;
  clock_skew_threshold_ms?: number;
  heartbeat_timeout_ms?: number;
  lateness_window_ms?: number;
  rolling_window_ms?: number;
  snapshot_interval_events?: number;
}

export interface CycleCompleteEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: CycleCompletePayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "cycle_complete";
}

export interface CycleCompletePayload {
  cycle_ms: number;
  ended_ts: number;
  ideal_ms: number;
  started_ts: number;
  unit_id?: string | null;
}

export interface DataQualityEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: DataQualityPayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "data_quality";
}

export interface DataQualityPayload {
  problem: DataQualityProblem;
  signal: string;
}

export type DataQualityProblem = "missing" | "stuck" | "out_of_range" | "recovered";

export type DataSource = "simulated" | "real";

export type DecisionAction = "approve" | "reject" | "defer";

export interface EdgeSettings {
  detector_version?: string;
  heartbeat_interval_ms?: number;
  iforest_contamination?: number;
  schema_version?: string;
  window_ms?: number;
}

export interface ExposureComparison {
  anomaly_kind: string;
  anomaly_signal: string;
  association_summary: string;
  exposed_defect_rate?: number | null;
  exposed_defects: number;
  exposed_total: number;
  insufficient_evidence: boolean;
  provenance?: ProvenanceTag;
  supporting_event_ids?: string[];
  unexposed_defect_rate?: number | null;
  unexposed_defects: number;
  unexposed_total: number;
  upstream_machine_id: string;
}

export interface FaultInjectionSpec {
  causal_to_defect?: boolean;
  description: string;
  downstream_effect_machine_id?: string | null;
  duration_s: number;
  fault_id: string;
  fault_type: FaultType;
  machine_id?: string | null;
  magnitude?: number;
  signal?: string | null;
  start_offset_s: number;
}

export type FaultType = "motor_temp_drift_and_slowdown" | "pressure_drop_quality_defect" | "local_defect_burst" | "sensor_silent" | "machine_jam" | "coincident_noise_spike" | "core_offline" | "llm_offline";

export interface HeartbeatEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: HeartbeatPayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "heartbeat";
}

export interface HeartbeatPayload {
  outbox_depth: number;
  state: MachineState;
}

export interface IncidentDetailResponse {
  incident: IncidentRecord;
}

export interface IncidentListResponse {
  incidents?: IncidentRecord[];
}

export interface IncidentRecord {
  affected_machine_id: string;
  evidence_event_ids?: string[];
  exposure_comparisons?: ExposureComparison[];
  incident_id: string;
  llm_explanation?: ReasonerOutput | null;
  llm_status?: "pending" | "completed" | "fallback" | "offline";
  opened_ts: number;
  recommendations?: RecommendationItem[];
  status?: IncidentStatus;
  summary: string;
  title: string;
  trigger: IncidentTrigger;
  updated_ts: number;
}

export interface IncidentSettings {
  defect_rate_limit?: number;
  incident_lookback_ms?: number;
  min_exposure_samples?: number;
  oee_drop_threshold?: number;
}

export type IncidentStatus = "open" | "acknowledged" | "resolved";

export type IncidentTrigger = "machine_down" | "defect_rate_exceeded" | "bottleneck_changed" | "sharp_oee_drop";

export interface InspectionEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: InspectionPayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "inspection";
}

export interface InspectionPayload {
  image_ref?: string | null;
  score: number;
  unit_id?: string | null;
  verdict: InspectionVerdict;
}

export type InspectionVerdict = "ok" | "defect";

export interface LineConfig {
  buffers: BufferConfig[];
  core?: CoreSettings;
  edge?: EdgeSettings;
  incidents?: IncidentSettings;
  is_placeholder?: boolean;
  line_id?: string;
  machines: MachineConfig[];
  planned_breaks?: PlannedBreakConfig[];
  schema_version?: string;
  shift_duration_s?: number;
}

export type LineEvent = StateChangeEvent | CycleCompleteEvent | UnitStartedEvent | AnomalyEvent | InspectionEvent | HeartbeatEvent | DataQualityEvent;

export interface LineStateResponse {
  as_of_ts: number;
  buffers: BufferSnapshot[];
  clock_skew_alerts?: ClockSkewAlert[];
  data_source?: DataSource | "mixed" | "unknown";
  last_applied_event_id?: string | null;
  line_id: string;
  machines: MachineSnapshot[];
  provenance?: ProvenanceTag;
  total_events_applied: number;
}

export interface LossBreakdown {
  blocked_ms?: number;
  down_ms?: number;
  planned_break_ms?: number;
  producing_ms?: number;
  setup_ms?: number;
  starved_ms?: number;
  unknown_ms?: number;
}

export interface MachineConfig {
  cycle_delay_ratio: number;
  cycle_jitter_ms: number;
  emit_unit_id?: boolean;
  id: string;
  ideal_cycle_ms: number;
  inspection_enabled?: boolean;
  inspection_signal?: string | null;
  name: string;
  nominal_cycle_ms: number;
  sensors: SensorConfig[];
  stage_index: number;
  transfer_out_ms: number;
}

export interface MachineMetrics {
  availability?: number | null;
  defect_count: number;
  good_count: number;
  losses: LossBreakdown;
  machine_id: string;
  oee?: number | null;
  performance?: number | null;
  planned_time_ms: number;
  quality?: number | null;
  run_time_ms: number;
  total_count: number;
  uninspected_count?: number;
  unknown_data_present?: boolean;
  window_ms: number;
}

export interface MachineSnapshot {
  clock_skew_flagged?: boolean;
  clock_skew_ms?: number | null;
  current_unit_id?: string | null;
  data_quality_issues?: string[];
  last_event_ts?: number | null;
  last_heartbeat_ts?: number | null;
  machine_id: string;
  outbox_depth?: number | null;
  stale?: boolean;
  stale_reason?: string | null;
  state: MachineState;
  state_since_ts?: number | null;
}

export type MachineState = "PRODUCING" | "STARVED" | "BLOCKED" | "DOWN" | "SETUP" | "UNKNOWN";

export interface MetricsResponse {
  as_of_ts: number;
  provenance?: ProvenanceTag;
  rolling_5m: WindowMetrics;
  shift: WindowMetrics;
}

export interface PlannedBreakConfig {
  duration_s: number;
  id: string;
  label: string;
  start_offset_s: number;
}

export type ProvenanceTag = "observed" | "model_output" | "assumption" | "inference" | "recommendation" | "simulated_outcome";

export interface ReasonerAction {
  action: string;
  priority: "low" | "medium" | "high";
  what_if_effect?: string | null;
}

export interface ReasonerMetricRef {
  name: string;
  tool_call_id: string;
  value?: number | string | null;
}

export interface ReasonerOutput {
  actions?: ReasonerAction[];
  confidence: ConfidenceLevel;
  evidence?: string[];
  headline: string;
  insufficient_evidence?: boolean;
  metrics?: ReasonerMetricRef[];
  provenance?: ProvenanceTag;
  suspected_root_cause?: string | null;
  unknowns?: string[];
}

export interface RecommendationDecisionRecord {
  decided_at_ts: number;
  decided_by: string;
  decision: DecisionAction;
  decision_id: string;
  incident_id: string;
  note: string;
  recommendation_id: string;
}

export interface RecommendationDecisionRequest {
  decided_by?: string;
  decision: DecisionAction;
  note?: string;
}

export interface RecommendationItem {
  action: string;
  incident_id: string;
  latest_decision?: RecommendationDecisionRecord | null;
  priority: "low" | "medium" | "high";
  provenance?: ProvenanceTag;
  recommendation_id: string;
  source?: "deterministic" | "llm";
  what_if_effect?: string | null;
}

export interface ScenarioConfig {
  data_source?: "simulated";
  description: string;
  duration_s: number;
  faults?: FaultInjectionSpec[];
  ground_truth: ScenarioGroundTruth;
  line_config_path?: string;
  name: string;
  scenario_id: string;
  seed: number;
  tick_ms?: number;
}

export interface ScenarioGroundTruth {
  expected_anomaly_machines?: string[];
  expected_bottleneck_machine?: string | null;
  expected_missing_data_machines?: string[];
  expected_root_cause_machine?: string | null;
  expected_root_cause_signal?: string | null;
  non_causal_coincident_machines?: string[];
  notes?: string;
}

export interface SensorConfig {
  name: string;
  noise_std: number;
  nominal: number;
  sample_rate_hz: number;
  thresholds: SensorThresholdConfig;
  unit: string;
}

export interface SensorThresholdConfig {
  debounce_samples?: number;
  ewma_alpha: number;
  ewma_z_threshold: number;
  high_clear: number;
  high_set: number;
  low_clear: number;
  low_set: number;
  missing_timeout_ms: number;
  out_of_range_max: number;
  out_of_range_min: number;
  stuck_window_ms: number;
}

export interface StateChangeEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: StateChangePayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "state_change";
}

export interface StateChangePayload {
  from: MachineState;
  reason_code: string;
  to: MachineState;
}

export interface StreamMessage {
  data: Record<string, unknown>;
  ts: number;
  type: "state" | "metrics" | "bottleneck" | "incident" | "event";
}

export interface UnitStartedEvent {
  boot_id: string;
  data_source: DataSource;
  detector_version: string;
  event_id: string;
  machine_id: string;
  payload: UnitStartedPayload;
  schema_version: string;
  seq: number;
  ts: number;
  type: "unit_started";
}

export interface UnitStartedPayload {
  started_ts: number;
  unit_id?: string | null;
}

export interface UnitVisitRecord {
  in_ts: number;
  inferred?: boolean;
  machine_id: string;
  out_ts?: number | null;
  unit_id: string;
  verdict?: InspectionVerdict | null;
}

export interface WhatIfChange {
  additional_downtime_ms?: number | null;
  buffer_capacity_override?: number | null;
  buffer_id?: string | null;
  cycle_time_delta_ms?: number | null;
  cycle_time_scale?: number | null;
  machine_id?: string | null;
}

export interface WhatIfMetricSummary {
  max_throughput_per_hour: number;
  mean_good_units: number;
  mean_throughput_per_hour: number;
  min_throughput_per_hour: number;
}

export interface WhatIfRequest {
  changes?: WhatIfChange[];
  horizon_minutes?: number;
  replications?: number;
  seed?: number;
}

export interface WhatIfResult {
  baseline: WhatIfMetricSummary;
  counterfactual: WhatIfMetricSummary;
  delta_percent?: number | null;
  delta_throughput_per_hour: number;
  horizon_minutes: number;
  provenance?: ProvenanceTag;
  replications: number;
  seed: number;
}

export interface WindowMetrics {
  good_units_out: number;
  line_throughput_per_hour?: number | null;
  machines: MachineMetrics[];
  uninspected_units_out?: number;
  window_end_ts: number;
  window_name: "rolling_5m" | "shift";
  window_start_ts: number;
}
