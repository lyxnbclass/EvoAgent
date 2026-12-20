import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "./App";
import type { ComparisonResponse, ExperimentDetail, ExperimentListResponse, Generation } from "./api";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const score = { split: "gate", successes: 2, task_count: 2, score: 1, measurement_status: "measured" };
const budget = { max_generations: 2, max_attempts: 10, max_provider_requests: 1_000, max_wall_seconds: 300, max_tokens: 50_000, unknown_token_policy: "reserve", unknown_token_reserve: 1_024 };
const usage = {
  attempts: 2, provider_requests: 0, wall_seconds: null, input_tokens: null, output_tokens: null, cost_usd: null,
  reserved_tokens: 1_024, tokens_accounted_for_budget: 1_024,
  search: { attempts: 1, provider_requests: 0, wall_seconds: null, input_tokens: null, output_tokens: null, cost_usd: null, reserved_tokens: 1_024 },
  final_evaluation: { attempts: 1, provider_requests: 0, wall_seconds: null, input_tokens: null, output_tokens: null, cost_usd: null, reserved_tokens: 0 },
};
const experiments: ExperimentListResponse = {
  page: 1, page_size: 100, total: 4,
  data: [
    experiment("exp-hc", "demo-hill-climb", "hill_climb"),
    experiment("exp-ppc", "demo-ppc", "ppc"),
    experiment("exp-ppc-reg", "demo-ppc-regularization", "ppc"),
    {
      ...experiment("exp-mismatch", "mismatch-eval", "hill_climb"),
      score_comparability_key: "sha256:different-key",
    },
  ],
};

function experiment(id: string, name: string, strategy: string) {
  return {
    experiment_id: id, name, strategy, mode: "DEMO" as const, dataset_id: "local-demo-v1", dataset_revision: "1",
    model_profile_id: "deterministic-evaluator-v1", model_id: "fake-deterministic-v1", status: "completed",
    current_generation: 1, created_at: "2026-11-17T01:00:00+00:00", updated_at: "2026-11-17T01:01:00+00:00",
    latest_gate_score: score, run_manifest_hash: `manifest-${id}`, score_comparability_key: "sha256:score-key",
  };
}

function detail(): ExperimentDetail {
  return {
    experiment_id: "exp-hc", name: "demo-hill-climb", strategy: "hill_climb", strategy_options: {}, mode: "DEMO",
    dataset_id: "local-demo-v1", dataset_revision: "1", split_counts: { train: 1, gate: 2, sealed: 0 },
    model_profile_id: "deterministic-evaluator-v1", model_id: "fake-deterministic-v1", model_settings: {},
    runtime_id: "fixture-runtime-v1", runtime_version: "1", evaluator_id: "fixture-evaluator-v1", evaluator_version: "1",
    metric_id: "task-pass-rate", metric_version: "1", evaluation_seed: 101, status: "completed", current_generation: 1,
    created_at: "2026-11-17T01:00:00+00:00", updated_at: "2026-11-17T01:01:00+00:00", frontier_candidate_id: "candidate-1",
    run_manifest_hash: "sha256:manifest-hash", score_comparability_key: "sha256:score-key", gate_score: score, budget, usage,
    sealed_access: "final-only", last_error: null, latest_job: null,
  };
}

const generation: Generation = {
  generation: 0,
  state: "completed",
  candidates: [{
    candidate_id: "candidate-1", parent_candidate_id: null, generation: 0, status: "accepted", gate_score: score,
    decision_reason: "Gate pass count improved", changed_paths: ["target/prompts/agent.md"], git_commit: "commit-1", git_tree_id: "tree-1", diff_digest: "sha256:diff",
  }],
};

function comparison(): ComparisonResponse {
  return {
    score_comparability_key: "sha256:score-key", gate_scores_comparable: true, search_budgets_identical: false,
    equal_budget_comparison: false, require_equal_budget: false, differing_evaluation_fields: [],
    runs: experiments.data.map((item) => ({
      run_id: item.experiment_id, experiment_id: item.experiment_id, name: item.name, strategy: item.strategy,
      mode: item.mode, status: item.status, run_manifest_hash: item.run_manifest_hash,
      score_comparability_key: item.score_comparability_key, gate_score: score, usage, budget,
      search_budget_fingerprint: `fingerprint-${item.experiment_id}`, task_outcomes: { "gate-001": "pass", "gate-002": "fail" },
    })),
  };
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  window.history.replaceState(null, "", "/experiments");
  window.localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/strategies")) {
      return jsonResponse({ data: [
        { id: "hill_climb", label: "Hill Climb", regularization_available: false },
        { id: "ppc", label: "PPC", regularization_available: true },
      ] });
    }
    if (url.endsWith("/datasets")) {
      return jsonResponse({ data: [{ id: "local-demo-v1", revision: "1", mode: "DEMO", split_counts: { train: 1, gate: 2, sealed: 0 }, digest: "sha256:demo" }] });
    }
    if (url.endsWith("/experiments") && init?.method === "POST") {
      return jsonResponse({ experiment_id: "exp-created", name: "new-demo", strategy: "ppc", mode: "DEMO", status: "initialized", run_manifest_hash: "sha256:new", score_comparability_key: "sha256:score-key" }, 201);
    }
    if (url.endsWith("/experiments/exp-created/runs") && init?.method === "POST") {
      return jsonResponse({ run_id: "exp-created", job_id: "job-created", status: "queued", run_manifest_hash: "sha256:new", score_comparability_key: "sha256:score-key", mode: "DEMO" }, 202);
    }
    if (url.endsWith("/jobs/job-created")) {
      return jsonResponse({ job_id: "job-created", experiment_id: "exp-created", operation: "run", status: "queued", attempt_number: 1, stage_checkpoint: "initialized", progress: { generation: 0, phase: "initialized" }, heartbeat_at: "2026-11-19T00:00:00Z", created_at: "2026-11-19T00:00:00Z", updated_at: "2026-11-19T00:00:00Z", error: null });
    }
    if (url.endsWith("/experiments/exp-created")) {
      return jsonResponse({ ...detail(), experiment_id: "exp-created", name: "new-demo", strategy: "ppc", status: "initialized", latest_job: null });
    }
    if (url.includes("/experiments?page_size=100")) return jsonResponse(experiments);
    if (url.endsWith("/experiments/exp-hc")) return jsonResponse(detail());
    if (url.endsWith("/experiments/not-found-audit")) {
      return new Response(
        JSON.stringify({ error: { code: "NOT_FOUND", message: "experiment was not found", details: {} } }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.endsWith("/generations")) return jsonResponse({ data: [generation] });
    if (url.endsWith("/candidates")) return jsonResponse({ data: generation.candidates });
    if (url.endsWith("/tasks?page_size=500")) return jsonResponse({ data: [], page: 1, page_size: 500, total: 0 });
    if (url.endsWith("/events")) return jsonResponse({ data: [] });
    if (url.endsWith("/comparisons") && init?.method === "POST") {
      const request = JSON.parse(String(init.body ?? "{}")) as { run_ids?: string[] };
      if (request.run_ids?.includes("exp-mismatch")) {
        return new Response(
          JSON.stringify({
            error: {
              code: "INCOMPARABLE_CONTRACT",
              message: "runs have different frozen Gate scoring contracts",
              details: { differing_fields: ["evaluation_tasks"] },
              request_id: "test-request",
            },
          }),
          { status: 409, headers: { "Content-Type": "application/json" } },
        );
      }
      return jsonResponse(comparison());
    }
    return jsonResponse({ error: { code: "NOT_FOUND", message: "missing test route", details: {} } });
  }));
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
  window.localStorage.clear();
});

describe("interactive dashboard pages", () => {
  it("shows persisted experiment rows and labels regularized PPC", async () => {
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Experiments" })).toBeInTheDocument();
    expect(await screen.findByText("PPC + regularization")).toBeInTheDocument();
    expect(screen.getByText("demo-hill-climb")).toBeInTheDocument();
  });

  it("creates a registered PPC DEMO and queues it with an idempotency key", async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole("link", { name: "New experiment" }));
    expect(await screen.findByRole("heading", { name: "New experiment" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Experiment name"), { target: { value: "new-demo" } });
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "ppc" } });
    fireEvent.click(screen.getByLabelText("Enable PPC regularization ablation"));
    fireEvent.click(screen.getByRole("button", { name: "Create experiment" }));
    expect(await screen.findByRole("heading", { name: "new-demo" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start DEMO run" }));
    expect(await screen.findByText("queued")).toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(
      "/api/v1/experiments/exp-created/runs",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({ "Idempotency-Key": expect.any(String) }),
      }),
    ));
  });

  it("switches languages and keeps the selected language across pages", async () => {
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Experiments" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Switch to Chinese" }));
    expect(await screen.findByRole("heading", { name: "实验" })).toBeInTheDocument();
    expect(window.localStorage.getItem("evoagent-language")).toBe("zh");
    expect(document.documentElement.lang).toBe("zh-CN");

    fireEvent.click(screen.getByRole("link", { name: "策略对照" }));
    expect(await screen.findByRole("heading", { name: "策略对照" })).toBeInTheDocument();
    expect(await screen.findByText("已选 3 条")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "切换为英文" }));
    expect(await screen.findByRole("heading", { name: "Strategy comparison" })).toBeInTheDocument();
    expect(window.localStorage.getItem("evoagent-language")).toBe("en");
  });

  it("shows N/A for unknown usage and displays reserve on run detail", async () => {
    window.history.replaceState(null, "", "/experiments/exp-hc");
    render(<App />);
    expect(await screen.findByRole("heading", { name: "demo-hill-climb" })).toBeInTheDocument();
    expect(screen.getByText("Evaluation cost").parentElement).toHaveTextContent("N/A");
    expect(screen.getByText("Budget reserve").parentElement).toHaveTextContent("1,024");
    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute("href", "/api/v1/runs/exp-hc/export?format=csv");
  });

  it("translates the API not-found error in Chinese", async () => {
    window.localStorage.setItem("evoagent-language", "zh");
    window.history.replaceState(null, "", "/experiments/not-found-audit");
    render(<App />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("未找到该实验。");
    expect(alert).not.toHaveTextContent("experiment was not found");
    expect(alert).toHaveTextContent("API 错误码：NOT_FOUND");
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
  });

  it("requests a comparable strategy result and shows budget inequality", async () => {
    window.history.replaceState(null, "", "/compare");
    render(<App />);
    expect(await screen.findByText("3 selected")).toBeInTheDocument();
    const compareButton = await screen.findByRole("button", { name: "Compare selected runs" });
    fireEvent.click(compareButton);
    expect(await screen.findByText("Different", { selector: "strong" })).toBeInTheDocument();
    expect(await screen.findAllByText("PPC + regularization")).not.toHaveLength(0);
    expect(screen.getByText("Per-task Gate matrix")).toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/v1/comparisons", expect.objectContaining({ method: "POST" })));
  });

  it("shows the persisted parent link and candidate evidence in lineage", async () => {
    window.history.replaceState(null, "", "/lineage/exp-hc");
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Candidate lineage" })).toBeInTheDocument();
    expect(await screen.findAllByText("Root candidate")).not.toHaveLength(0);
    expect(screen.getByText("Permitted changed paths")).toBeInTheDocument();
    expect(screen.getByText("target/prompts/agent.md")).toBeInTheDocument();
  });

  it("asks the API why mismatched score contracts are blocked and shows exact fields", async () => {
    window.history.replaceState(null, "", "/compare");
    render(<App />);
    expect(await screen.findByText("3 selected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Switch to Chinese" }));
    fireEvent.click(await screen.findByLabelText(/exp-mismatch/));
    expect(await screen.findByRole("alert")).toHaveTextContent("这些记录使用不同的冻结 Gate 评分契约，API 会拒绝直接对照。");
    fireEvent.click(screen.getByRole("button", { name: "查看对照被拒绝的原因" }));
    expect(await screen.findByText("运行记录的冻结 Gate 评分契约不同")).toBeInTheDocument();
    expect(await screen.findByText("不一致的评测字段：evaluation_tasks")).toBeInTheDocument();
  });
});
