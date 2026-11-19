import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { ExperimentListResponse } from "../api";
import { useApiResource } from "../hooks/useApiResource";
import { formatDate, formatPercent, statusLabel, strategyLabel } from "../format";
import { LoadState } from "../components/LoadState";
import { useI18n } from "../i18n";

export function ExperimentsPage() {
  const { t, language } = useI18n();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [strategy, setStrategy] = useState("all");
  const [dataset, setDataset] = useState("all");
  const url = `/api/v1/experiments?page_size=100${search.trim() ? `&search=${encodeURIComponent(search.trim())}` : ""}`;
  const resource = useApiResource<ExperimentListResponse>(url);
  const experiments = resource.data?.data ?? [];

  const options = useMemo(() => ({
    statuses: [...new Set(experiments.map((item) => item.status))].sort(),
    strategies: [...new Set(experiments.map((item) => item.strategy))].sort(),
    datasets: [...new Set(experiments.map((item) => item.dataset_id))].sort(),
  }), [experiments]);
  const filtered = experiments.filter((item) =>
    (status === "all" || item.status === status)
    && (strategy === "all" || item.strategy === strategy)
    && (dataset === "all" || item.dataset_id === dataset),
  );

  return (
    <section className="page-stack">
      <div className="page-heading">
        <div><div className="eyebrow">{t("Evaluation records")}</div><h1>{t("Experiments")}</h1><p>{t("Persisted runs from the local EvoAgent engine.")}</p></div>
        <Link className="button button-primary" to="/experiments/new">{t("New experiment")}</Link>
      </div>
      <div className="filter-panel" aria-label={t("Experiment filters")}>
        <label className="search-field">{t("Search by name or ID")}<input aria-label={t("Search experiments…")} value={search} onChange={(event) => setSearch(event.target.value)} placeholder={t("Search experiments…")} /></label>
        <label>{t("Status")}<select value={status} onChange={(event) => setStatus(event.target.value)}><option value="all">{t("All statuses")}</option>{options.statuses.map((value) => <option key={value} value={value}>{t(statusLabel(value))}</option>)}</select></label>
        <label>{t("Strategy")}<select value={strategy} onChange={(event) => setStrategy(event.target.value)}><option value="all">{t("All strategies")}</option>{options.strategies.map((value) => <option key={value} value={value}>{t(strategyLabel(value))}</option>)}</select></label>
        <label>{t("Dataset")}<select value={dataset} onChange={(event) => setDataset(event.target.value)}><option value="all">{t("All datasets")}</option>{options.datasets.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
      </div>
      <LoadState loading={resource.loading} error={resource.error} retry={resource.retry} empty={Boolean(resource.data && experiments.length === 0)} emptyTitle={t("No persisted experiments yet")} emptyMessage={t("Create a DEMO experiment to begin.")}>
        {filtered.length === 0 ? (
          <div className="state-card state-empty"><strong>{t("No experiments match these filters")}</strong><p>{t("Clear a filter or use a different search term.")}</p></div>
        ) : (
          <div className="table-panel"><div className="table-heading"><div><h2>{t("Run history")}</h2><span>{t("{{count}} of {{total}} records", { count: filtered.length, total: resource.data?.total ?? filtered.length })}</span></div><Link className="button button-primary" to="/compare">{t("Compare completed runs")}</Link></div>
            <div className="table-scroll"><table><thead><tr><th>{t("Created")}</th><th>{t("Experiment")}</th><th>{t("Strategy")}</th><th>{t("Dataset / split")}</th><th>{t("Model")}</th><th>{t("Generation")}</th><th>{t("Status")}</th><th>{t("Gate score")}</th><th>{t("Mode")}</th></tr></thead>
              <tbody>{filtered.map((item) => <tr key={item.experiment_id}>
                <td className="nowrap">{formatDate(item.created_at, language)}</td>
                <td><Link className="record-link" to={`/experiments/${encodeURIComponent(item.experiment_id)}`}>{item.name}</Link><small className="mono muted">{item.experiment_id}</small></td>
                <td>{t(item.name.includes("regularization") ? "PPC + regularization" : strategyLabel(item.strategy))}</td>
                <td>{item.dataset_id}<small className="muted">{t("rev {{revision}}", { revision: item.dataset_revision })}</small></td>
                <td>{item.model_profile_id}<small className="muted">{item.model_id}</small></td>
                <td>{item.current_generation}</td>
                <td><span className={`status-tag status-${item.status}`}>{t(statusLabel(item.status))}</span></td>
                <td><strong>{formatPercent(item.latest_gate_score.score)}</strong><small className="muted">{item.latest_gate_score.successes}/{item.latest_gate_score.task_count} {t("Gate")}</small></td>
                <td><span className={`mode-tag mode-${item.mode.toLowerCase()}`}>{item.mode}</span></td>
              </tr>)}</tbody>
            </table></div>
          </div>
        )}
      </LoadState>
      <p className="footnote">{t("Scores and run state are read from SQLite through the local API. Usage details and budget reserve are available in each record.")}</p>
    </section>
  );
}
