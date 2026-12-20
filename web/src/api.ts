export type ScoreSummary = {
  split: string;
  successes: number;
  task_count: number;
  score: number | null;
  measurement_status: string;
};

export type UsageBucket = {
  attempts: number;
  provider_requests: number;
  wall_seconds: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  reserved_tokens: number;
};

export type UsageSummary = UsageBucket & {
  tokens_accounted_for_budget: number;
  search: UsageBucket;
  final_evaluation: UsageBucket;
};

export type Budget = {
  max_generations: number;
  max_attempts: number;
  max_provider_requests: number;
  max_wall_seconds: number;
  max_tokens: number;
  unknown_token_policy: string;
  unknown_token_reserve: number;
};

export type StrategyRegistryItem = {
  id: "hill_climb" | "ppc";
  label: string;
  regularization_available: boolean;
};

export type StrategyRegistryResponse = { data: StrategyRegistryItem[] };

export type DatasetRegistryItem = {
  id: string;
  revision: string;
  mode: "DEMO" | "REAL";
  split_counts: Record<string, number>;
  digest: string;
};

export type DatasetRegistryResponse = { data: DatasetRegistryItem[] };

export type ExperimentCreateRequest = {
  name: string;
  dataset_id: string;
  model_profile_id: string;
  strategy: "hill_climb" | "ppc";
  regularization: {
    enabled: boolean;
    max_changed_files: number;
    max_changed_lines: number;
  };
  target_id: string;
  budgets: Budget;
  seed: number;
};

export type ExperimentCreatedResponse = {
  experiment_id: string;
  name: string;
  strategy: "hill_climb" | "ppc";
  mode: "DEMO" | "REAL";
  status: string;
  run_manifest_hash: string;
  score_comparability_key: string;
};

export type EnqueueRunResponse = {
  run_id: string;
  job_id: string;
  status: string;
  run_manifest_hash: string;
  score_comparability_key: string;
  mode: "DEMO" | "REAL";
};

export type JobView = {
  job_id: string;
  experiment_id: string;
  operation: "run" | "resume";
  status: string;
  attempt_number: number;
  stage_checkpoint: string | null;
  progress: Record<string, string | number | boolean | null>;
  heartbeat_at: string | null;
  created_at: string;
  updated_at: string;
  error: string | null;
};

export type ExperimentListItem = {
  experiment_id: string;
  name: string;
  strategy: string;
  mode: "DEMO" | "REAL";
  dataset_id: string;
  dataset_revision: string;
  model_profile_id: string;
  model_id: string;
  status: string;
  current_generation: number;
  created_at: string;
  updated_at: string;
  latest_gate_score: ScoreSummary;
  run_manifest_hash: string;
  score_comparability_key: string;
};

export type ExperimentListResponse = {
  data: ExperimentListItem[];
  page: number;
  page_size: number;
  total: number;
};

export type ExperimentDetail = {
  experiment_id: string;
  name: string;
  strategy: string;
  strategy_options: Record<string, unknown>;
  mode: "DEMO" | "REAL";
  dataset_id: string;
  dataset_revision: string;
  split_counts: Record<string, number>;
  model_profile_id: string;
  model_id: string;
  model_settings: Record<string, unknown>;
  runtime_id: string;
  runtime_version: string;
  evaluator_id: string;
  evaluator_version: string;
  metric_id: string;
  metric_version: string;
  evaluation_seed: number;
  status: string;
  current_generation: number;
  created_at: string;
  updated_at: string;
  frontier_candidate_id: string | null;
  run_manifest_hash: string;
  score_comparability_key: string;
  gate_score: ScoreSummary;
  budget: Budget;
  usage: UsageSummary;
  sealed_access: string;
  last_error: string | null;
  latest_job: JobView | null;
};

export type Candidate = {
  candidate_id: string;
  parent_candidate_id: string | null;
  generation: number;
  status: string;
  gate_score: ScoreSummary;
  decision_reason: string | null;
  changed_paths: string[];
  git_commit: string | null;
  git_tree_id: string | null;
  diff_digest: string | null;
};

export type Generation = {
  generation: number;
  state: string | null;
  candidates: Candidate[];
};

export type TaskOutcome = {
  candidate_id: string;
  generation: number;
  role: "train" | "gate";
  source_kind: string;
  probe_index: number | null;
  task_id: string;
  outcome: "pass" | "fail" | "timeout" | "infra_error";
  wall_seconds: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  tool_call_count?: number;
  model_response_digest?: string | null;
  score: number;
};

export type TimelineEvent = {
  event_id: string;
  kind: string;
  occurred_at: string | null;
  generation: number;
  candidate_id: string | null;
  from_state: string | null;
  to_state: string | null;
  stage_id: string | null;
  event_type: string | null;
  role: string | null;
  observed_fact: string | null;
  failure_category: string | null;
  elapsed_ms: number | null;
  evidence_refs: string[];
  lesson_ids: string[];
};

export type RunSummary = {
  run_id: string;
  experiment_id: string;
  status: string;
  phase: string;
  mode: "DEMO" | "REAL";
  current_generation: number;
  max_generations: number;
  run_manifest_hash: string;
  score_comparability_key: string;
  gate_score: ScoreSummary;
  usage: UsageSummary;
  last_error: string | null;
};

export type ComparisonRun = {
  run_id: string;
  experiment_id: string;
  name: string;
  strategy: string;
  mode: "DEMO" | "REAL";
  status: string;
  run_manifest_hash: string;
  score_comparability_key: string;
  gate_score: ScoreSummary;
  usage: UsageSummary;
  budget: Budget;
  search_budget_fingerprint: string;
  task_outcomes: Record<string, string>;
};

export type ComparisonResponse = {
  score_comparability_key: string;
  gate_scores_comparable: boolean;
  search_budgets_identical: boolean;
  equal_budget_comparison: boolean;
  require_equal_budget: boolean;
  differing_evaluation_fields: string[];
  runs: ComparisonRun[];
};

export type TaskOutcomesResponse = {
  data: TaskOutcome[];
  page: number;
  page_size: number;
  total: number;
};

export type CandidateListResponse = { data: Candidate[] };
export type GenerationsResponse = { data: Generation[] };
export type EventsResponse = { data: TimelineEvent[] };

const API_PREFIX = "/api/v1";

export async function listExperiments(search = ""): Promise<ExperimentListResponse> {
  const query = search ? `?search=${encodeURIComponent(search)}&page_size=100` : "?page_size=100";
  return fetchJson<ExperimentListResponse>(`${API_PREFIX}/experiments${query}`);
}

export async function getExperiment(experimentId: string): Promise<ExperimentDetail> {
  return fetchJson<ExperimentDetail>(`${API_PREFIX}/experiments/${encodeURIComponent(experimentId)}`);
}

export async function getStrategies(): Promise<StrategyRegistryResponse> {
  return fetchJson<StrategyRegistryResponse>(`${API_PREFIX}/strategies`);
}

export async function getDatasets(): Promise<DatasetRegistryResponse> {
  return fetchJson<DatasetRegistryResponse>(`${API_PREFIX}/datasets`);
}

export async function createExperiment(
  request: ExperimentCreateRequest,
): Promise<ExperimentCreatedResponse> {
  return fetchJson<ExperimentCreatedResponse>(`${API_PREFIX}/experiments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

export async function startRun(
  experimentId: string,
  idempotencyKey: string,
): Promise<EnqueueRunResponse> {
  return fetchJson<EnqueueRunResponse>(
    `${API_PREFIX}/experiments/${encodeURIComponent(experimentId)}/runs`,
    { method: "POST", headers: { "Idempotency-Key": idempotencyKey } },
  );
}

export async function cancelRun(runId: string): Promise<JobView> {
  return fetchJson<JobView>(`${API_PREFIX}/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
  });
}

export async function resumeRun(
  runId: string,
  idempotencyKey: string,
): Promise<EnqueueRunResponse> {
  return fetchJson<EnqueueRunResponse>(
    `${API_PREFIX}/runs/${encodeURIComponent(runId)}/resume`,
    { method: "POST", headers: { "Idempotency-Key": idempotencyKey } },
  );
}

export async function getJob(jobId: string): Promise<JobView> {
  return fetchJson<JobView>(`${API_PREFIX}/jobs/${encodeURIComponent(jobId)}`);
}

export async function getGenerations(runId: string): Promise<Generation[]> {
  const response = await fetchJson<GenerationsResponse>(`${API_PREFIX}/runs/${encodeURIComponent(runId)}/generations`);
  return response.data;
}

export async function getCandidates(runId: string): Promise<Candidate[]> {
  const response = await fetchJson<CandidateListResponse>(`${API_PREFIX}/runs/${encodeURIComponent(runId)}/candidates`);
  return response.data;
}

export async function getTasks(runId: string): Promise<TaskOutcome[]> {
  const response = await fetchJson<TaskOutcomesResponse>(`${API_PREFIX}/runs/${encodeURIComponent(runId)}/tasks?page_size=500`);
  return response.data;
}

export async function getEvents(runId: string): Promise<TimelineEvent[]> {
  const response = await fetchJson<EventsResponse>(`${API_PREFIX}/runs/${encodeURIComponent(runId)}/events`);
  return response.data;
}

export async function compareRuns(runIds: string[], requireEqualBudget = false): Promise<ComparisonResponse> {
  return fetchJson<ComparisonResponse>(`${API_PREFIX}/comparisons`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_ids: runIds, require_equal_budget: requireEqualBudget }),
  });
}

export function exportUrl(runId: string, format: "json" | "csv"): string {
  return `${API_PREFIX}/runs/${encodeURIComponent(runId)}/export?format=${format}`;
}

type ErrorEnvelope = {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
  };
};

export class ApiRequestError extends Error {
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly status: number;

  constructor(status: number, code: string, message: string, details: Record<string, unknown>) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export async function fetchJson<T>(
  url: string,
  init?: RequestInit,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error: unknown) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiRequestError(0, "API_UNAVAILABLE", "The local API could not be reached.", {});
  }

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new ApiRequestError(
      response.status,
      "INVALID_API_RESPONSE",
      "The API returned an unreadable response.",
      {},
    );
  }
  if (!response.ok) {
    const error = payload as ErrorEnvelope;
    throw new ApiRequestError(
      response.status,
      error.error?.code ?? "API_ERROR",
      error.error?.message ?? `Request failed (${response.status}).`,
      error.error?.details ?? {},
    );
  }
  return payload as T;
}

export function unwrapData<T>(payload: { data: T }): T {
  return payload.data;
}
