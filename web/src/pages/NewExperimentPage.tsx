import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ApiRequestError,
  createExperiment,
  type DatasetRegistryResponse,
  type ExperimentCreateRequest,
  type StrategyRegistryResponse,
} from "../api";
import { useI18n } from "../i18n";
import { LoadState } from "../components/LoadState";
import { useApiResource } from "../hooks/useApiResource";

const MODEL_PROFILE_ID = "deterministic-evaluator-v1";
const DEFAULT_BUDGETS = {
  max_generations: 2,
  max_attempts: 10,
  max_provider_requests: 1_000,
  max_wall_seconds: 300,
  max_tokens: 50_000,
  unknown_token_policy: "reserve",
  unknown_token_reserve: 1_024,
};

export function NewExperimentPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const strategies = useApiResource<StrategyRegistryResponse>("/api/v1/strategies");
  const datasets = useApiResource<DatasetRegistryResponse>("/api/v1/datasets");
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState<"hill_climb" | "ppc">("hill_climb");
  const [datasetId, setDatasetId] = useState("local-demo-v1");
  const [regularization, setRegularization] = useState(false);
  const [maxGenerations, setMaxGenerations] = useState(DEFAULT_BUDGETS.max_generations);
  const [maxAttempts, setMaxAttempts] = useState(DEFAULT_BUDGETS.max_attempts);
  const [maxWallSeconds, setMaxWallSeconds] = useState(DEFAULT_BUDGETS.max_wall_seconds);
  const [maxTokens, setMaxTokens] = useState(DEFAULT_BUDGETS.max_tokens);
  const [seed, setSeed] = useState(42);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiRequestError | null>(null);

  const minAttempts = minimumAttempts(strategy, maxGenerations);
  const setGenerationLimit = (value: number) => {
    setMaxGenerations(value);
    setMaxAttempts((current) => Math.max(current, minimumAttempts(strategy, value)));
  };
  const setStrategyChoice = (value: "hill_climb" | "ppc") => {
    setStrategy(value);
    setMaxAttempts((current) => Math.max(current, minimumAttempts(value, maxGenerations)));
  };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const dataset = datasets.data?.data.find((item) => item.id === datasetId);
    if (!dataset || submitting) return;
    setSubmitting(true);
    setError(null);
    const request: ExperimentCreateRequest = {
      name: name.trim(),
      dataset_id: dataset.id,
      model_profile_id: MODEL_PROFILE_ID,
      strategy,
      regularization: {
        enabled: strategy === "ppc" && regularization,
        max_changed_files: 10,
        max_changed_lines: 500,
      },
      target_id: "approved-coding-agent",
      budgets: {
        ...DEFAULT_BUDGETS,
        max_generations: maxGenerations,
        max_attempts: maxAttempts,
        max_wall_seconds: maxWallSeconds,
        max_tokens: maxTokens,
      },
      seed,
    };
    try {
      const created = await createExperiment(request);
      navigate(`/experiments/${encodeURIComponent(created.experiment_id)}`);
    } catch (reason: unknown) {
      setError(
        reason instanceof ApiRequestError
          ? reason
          : new ApiRequestError(0, "API_ERROR", "An unexpected error occurred.", {}),
      );
    } finally {
      setSubmitting(false);
    }
  }

  const registryLoading = strategies.loading || datasets.loading;
  const registryError = strategies.error ?? datasets.error;

  return (
    <section className="page-stack">
      <div className="breadcrumb"><Link to="/experiments">{t("Experiments")}</Link><span>/</span><span>{t("New experiment")}</span></div>
      <div className="page-heading">
        <div><div className="eyebrow">{t("Persisted configuration")}</div><h1>{t("New experiment")}</h1><p>{t("Choose a registered strategy and dataset, then save the immutable DEMO configuration.")}</p></div>
        <span className="mode-tag mode-demo">DEMO</span>
      </div>
      <LoadState loading={registryLoading} error={registryError} retry={() => { strategies.retry(); datasets.retry(); }}>
        <form className="section-card new-experiment-form" onSubmit={(event) => void submit(event)}>
          {error && <div className="notice notice-error" role="alert"><strong>{t(error.message)}</strong><small>{t("API code: {{code}}", { code: error.code })}</small></div>}
          <div className="form-grid">
            <label className="form-field form-field-wide">{t("Experiment name")}
              <input required maxLength={128} value={name} onChange={(event) => setName(event.target.value)} placeholder={t("e.g. demo-hill-climb")}/>
            </label>
            <label className="form-field">{t("Strategy")}
              <select value={strategy} onChange={(event) => setStrategyChoice(event.target.value as "hill_climb" | "ppc")}>
                {(strategies.data?.data ?? []).map((item) => <option key={item.id} value={item.id}>{t(item.label)}</option>)}
              </select>
            </label>
            <label className="form-field">{t("Dataset")}
              <select value={datasetId} onChange={(event) => setDatasetId(event.target.value)}>
                {(datasets.data?.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.id} · {t("rev {{revision}}", { revision: item.revision })}</option>)}
              </select>
            </label>
            <label className="form-field">{t("Evaluator profile")}
              <input value={MODEL_PROFILE_ID} readOnly aria-readonly="true"/>
            </label>
            <label className="form-field">{t("Run seed")}
              <input type="number" min={0} max={2_147_483_647} value={seed} onChange={(event) => setSeed(Number(event.target.value))}/>
            </label>
            <label className="form-field">{t("Max generations")}
              <input type="number" min={1} max={100} value={maxGenerations} onChange={(event) => setGenerationLimit(Number(event.target.value))}/>
            </label>
            <label className="form-field">{t("Max attempts")}
              <input type="number" min={minAttempts} max={1_000} value={maxAttempts} onChange={(event) => setMaxAttempts(Number(event.target.value))}/>
              <small>{t("Minimum for this strategy: {{count}}", { count: minAttempts })}</small>
            </label>
            <label className="form-field">{t("Max wall seconds")}
              <input type="number" min={1} max={86_400} value={maxWallSeconds} onChange={(event) => setMaxWallSeconds(Number(event.target.value))}/>
            </label>
            <label className="form-field">{t("Max tokens")}
              <input type="number" min={1} max={10_000_000} value={maxTokens} onChange={(event) => setMaxTokens(Number(event.target.value))}/>
              <small>{t("Unknown provider usage is reserved and remains N/A.")}</small>
            </label>
            {strategy === "ppc" && <label className="check-control form-field-wide"><input type="checkbox" checked={regularization} onChange={(event) => setRegularization(event.target.checked)}/>{t("Enable PPC regularization ablation")}</label>}
          </div>
          <div className="notice notice-info"><strong>{t("Deterministic DEMO only")}</strong><p>{t("This uses the registered local fixture and fake evaluator. No model credentials or paid API calls are used.")}</p></div>
          <div className="form-actions"><Link className="button button-secondary" to="/experiments">{t("Back")}</Link><button className="button button-primary" type="submit" disabled={submitting || !datasets.data?.data.length}>{submitting ? t("Saving…") : t("Create experiment")}</button></div>
        </form>
      </LoadState>
    </section>
  );
}

function minimumAttempts(strategy: "hill_climb" | "ppc", generations: number): number {
  return strategy === "ppc" ? 4 * generations + 1 : 2 * generations + 1;
}
