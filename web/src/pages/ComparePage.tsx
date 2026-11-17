import { useEffect, useRef, useState } from "react";
import type { ComparisonResponse, ExperimentListItem, ExperimentListResponse } from "../api";
import { compareRuns, exportUrl, getGenerations } from "../api";
import { ScoreBars, GenerationChart, type ScoreSeries } from "../components/Charts";
import { LoadState } from "../components/LoadState";
import { ApiRequestError } from "../api";
import { formatNumber, formatPercent, statusLabel, strategyLabel } from "../format";
import { useApiResource } from "../hooks/useApiResource";
import { useI18n } from "../i18n";

type ComparisonView = { comparison: ComparisonResponse; series: ScoreSeries[] };

export function ComparePage() {
  const { t } = useI18n();
  const records = useApiResource<ExperimentListResponse>("/api/v1/experiments?page_size=100");
  const [selected, setSelected] = useState<string[]>([]);
  const [requireEqualBudget, setRequireEqualBudget] = useState(false);
  const [comparisonView, setComparisonView] = useState<ComparisonView | null>(null);
  const [compareError, setCompareError] = useState<ApiRequestError | null>(null);
  const [comparing, setComparing] = useState(false);
  const defaulted = useRef(false);
  const completed = (records.data?.data ?? []).filter((item) => item.status === "completed");
  const selectedRecords = completed.filter((item) => selected.includes(item.experiment_id));
  const selectedModes = new Set(selectedRecords.map((item) => item.mode));
  const selectedKeys = new Set(selectedRecords.map((item) => item.score_comparability_key));
  const blockedReason = selectedModes.size > 1
    ? t("DEMO and REAL records cannot be compared together. Select records from one mode.")
    : selectedKeys.size > 1
      ? t("These records use different frozen Gate scoring contracts. The API will reject a direct comparison.")
      : null;

  useEffect(() => {
    if (records.data && !defaulted.current) {
      defaulted.current = true;
      const byContract = new Map<string, ExperimentListItem[]>();
      for (const item of completed) {
        const key = `${item.mode}:${item.score_comparability_key}`;
        byContract.set(key, [...(byContract.get(key) ?? []), item]);
      }
      const defaultGroup = [...byContract.values()].find((group) => group.length >= 2);
      if (defaultGroup) setSelected(defaultGroup.slice(0, 3).map((item) => item.experiment_id));
    }
  }, [records.data, completed]);

  function toggle(id: string) {
    setSelected((current) => current.includes(id)
      ? current.filter((value) => value !== id)
      : current.length < 20 ? [...current, id] : current);
    setComparisonView(null);
    setCompareError(null);
  }

  async function runComparison() {
    if (selected.length < 2) return;
    setComparing(true);
    setCompareError(null);
    setComparisonView(null);
    try {
      const comparison = await compareRuns(selected, requireEqualBudget);
      const generations = await Promise.all(comparison.runs.map((run) => getGenerations(run.run_id)));
      const series = comparison.runs.map((run, index) => ({
        id: run.run_id,
        label: displayStrategy(run.strategy, run.name, t),
        generations: generations[index] ?? [],
      }));
      setComparisonView({ comparison, series });
    } catch (error: unknown) {
      setCompareError(error instanceof ApiRequestError
        ? error
        : new ApiRequestError(0, "API_ERROR", t("The comparison could not be loaded."), {}));
    } finally {
      setComparing(false);
    }
  }

  const retry = () => { void runComparison(); };

  return (
    <section className="page-stack">
      <div className="page-heading"><div><div className="eyebrow">{t("Comparable evaluation")}</div><h1>{t("Strategy comparison")}</h1><p>{t("Select completed records that share the same frozen Gate evaluation contract.")}</p></div><span className="mode-pill">{t("Server-scored")}</span></div>
      {records.data?.data.some((item) => item.mode === "DEMO") && <div className="demo-banner"><strong>{t("DEMO records")}</strong><span>{t("Fixture outcomes are synthetic and do not establish a real performance improvement.")}</span></div>}
      <LoadState loading={records.loading} error={records.error} retry={records.retry} empty={Boolean(records.data && completed.length === 0)} emptyTitle={t("No completed runs available")} emptyMessage={t("Only completed records can be compared. Run DEMO through the engine CLI, then reload this page.")}>
        <section className="section-card selection-card"><div className="section-title"><div><span className="eyebrow">{t("Completed runs")}</span><h2>{t("Choose two or more records")}</h2></div><span className="selection-count">{t("{{count}} selected", { count: selected.length })}</span></div>
          <div className="selection-grid">{completed.map((item) => <label className={`selection-item ${selected.includes(item.experiment_id) ? "selection-active" : ""}`} key={item.experiment_id}>
            <input type="checkbox" checked={selected.includes(item.experiment_id)} onChange={() => toggle(item.experiment_id)} disabled={!selected.includes(item.experiment_id) && selected.length >= 20} />
            <span className="selection-copy"><strong>{displayStrategy(item.strategy, item.name, t)}</strong><small>{item.name} · {item.dataset_id} {t("rev {{revision}}", { revision: item.dataset_revision })}</small><small className="mono">{item.experiment_id}</small></span>
            <span className="selection-score">{formatPercent(item.latest_gate_score.score)}<small>{item.latest_gate_score.successes}/{item.latest_gate_score.task_count} {t("Gate")}</small></span>
            <span className={`mode-tag mode-${item.mode.toLowerCase()}`}>{item.mode}</span>
          </label>)}</div>
          {blockedReason && <div className="notice notice-error" role="alert"><strong>{t("Comparison blocked")}</strong><p>{blockedReason}</p></div>}
          <div className="compare-controls"><label className="check-control"><input type="checkbox" checked={requireEqualBudget} onChange={(event) => { setRequireEqualBudget(event.target.checked); setComparisonView(null); setCompareError(null); }} /> {t("Require identical search budget and Train exposure")}</label>
            <button className="button button-primary" type="button" disabled={selected.length < 2 || comparing} onClick={() => void runComparison()}>{comparing ? t("Checking…") : blockedReason ? t("Check why comparison is blocked") : t("Compare selected runs")}</button></div>
        </section>
      </LoadState>
      {compareError && <LoadState loading={comparing} error={compareError} retry={retry}>{null}</LoadState>}
      {comparing && !compareError && <div className="state-card" role="status"><span className="spinner" aria-hidden="true" />{t("Checking persisted contracts and fetching generation records…")}</div>}
      {comparisonView && <ComparisonResults view={comparisonView} />}
    </section>
  );
}

function ComparisonResults({ view }: { view: ComparisonView }) {
  const { t } = useI18n();
  const { comparison, series } = view;
  const baseline = comparison.runs[0];
  const taskIds = [...new Set(comparison.runs.flatMap((run) => Object.keys(run.task_outcomes)))].sort();
  return (
    <div className="page-stack results-stack">
      <div className="comparison-status"><div><span className="eyebrow">{t("Gate score comparability")}</span><strong className="status-yes">{t(comparison.gate_scores_comparable ? "Comparable" : "Not comparable")}</strong><small className="mono">{comparison.score_comparability_key}</small></div>
        <div><span className="eyebrow">{t("Search budget")}</span><strong className={comparison.search_budgets_identical ? "status-yes" : "status-warning"}>{t(comparison.search_budgets_identical ? "Identical" : "Different")}</strong><small>{t(comparison.search_budgets_identical ? "Equal-budget comparison" : "Scores are comparable; search effort differs.")}</small></div></div>
      {!comparison.search_budgets_identical && <div className="notice notice-warning"><strong>{t("Unequal search budgets")}</strong><p>{t("This comparison does not support an equal-budget causal claim. Budget, proposer settings, Train exposure, or seed design differs.")}</p></div>}
      <section className="section-card"><SectionTitle title={t("Certified Gate pass rate")} description={t("Numerator and denominator are persisted on the server.")} /><ScoreBars runs={comparison.runs} /></section>
      <section className="section-card"><SectionTitle title={t("Candidate scores by generation")} description={t("Each point is a stored candidate Gate result. Generation budgets can differ.")} /><GenerationChart series={series} /></section>
      <section className="section-card"><SectionTitle title={t("Paired run metrics")} description={t("Unavailable usage and prices remain N/A; reserved budget is shown separately.")} />
        <div className="table-scroll"><table><thead><tr><th>{t("Strategy")}</th><th>{t("Mode / status")}</th><th>{t("Gate")}</th><th>{t("Tokens")}</th><th>{t("Reserve")}</th><th>{t("Runtime")}</th><th>{t("Cost")}</th><th>{t("Equal-budget fingerprint")}</th><th>{t("Exports")}</th></tr></thead><tbody>{comparison.runs.map((run) => <tr key={run.run_id}><td><strong>{displayStrategy(run.strategy, run.name, t)}</strong><small className="mono muted">{run.run_id}</small></td><td><span className={`mode-tag mode-${run.mode.toLowerCase()}`}>{run.mode}</span><small>{t(statusLabel(run.status))}</small></td><td>{formatPercent(run.gate_score.score)}<small>{run.gate_score.successes}/{run.gate_score.task_count} {t("Gate")}</small></td><td>{run.usage.input_tokens === null || run.usage.output_tokens === null ? "N/A" : (run.usage.input_tokens + run.usage.output_tokens).toLocaleString()}</td><td>{run.usage.reserved_tokens.toLocaleString()}</td><td>{run.usage.wall_seconds === null ? "N/A" : `${formatNumber(run.usage.wall_seconds)} s`}</td><td>{run.usage.cost_usd === null ? "N/A" : `$${formatNumber(run.usage.cost_usd, 4)}`}</td><td><code title={run.search_budget_fingerprint}>{run.search_budget_fingerprint.slice(0, 18)}…</code></td><td className="export-links"><a href={exportUrl(run.run_id, "json")}>JSON</a><a href={exportUrl(run.run_id, "csv")}>CSV</a></td></tr>)}</tbody></table></div>
      </section>
      <section className="section-card"><SectionTitle title={t("Per-task Gate matrix")} description={t("Outcomes compare the first selected run with each other run; no aggregate is invented.")} />
        <div className="table-scroll"><table><thead><tr><th>{t("Task")}</th>{comparison.runs.map((run) => <th key={run.run_id}>{displayStrategy(run.strategy, run.name, t)}</th>)}<th>{t("Compared with baseline")}</th></tr></thead><tbody>{taskIds.map((taskId) => {
          const first = baseline?.task_outcomes[taskId];
          const solved = first !== "pass" && comparison.runs.some((run, index) => index > 0 && run.task_outcomes[taskId] === "pass");
          const regressed = first === "pass" && comparison.runs.some((run, index) => index > 0 && run.task_outcomes[taskId] !== "pass");
          return <tr key={taskId}><td className="mono">{taskId}</td>{comparison.runs.map((run) => <td key={run.run_id}><Outcome value={run.task_outcomes[taskId]} /></td>)}<td>{solved ? <span className="outcome-solved">{t("New pass")}</span> : regressed ? <span className="outcome-regressed">{t("Regression")}</span> : "—"}</td></tr>;
        })}</tbody></table></div>
      </section>
      <p className="footnote">{t("A single run per strategy is a one-off observation. This page reports no confidence interval or significance test.")}</p>
    </div>
  );
}

function SectionTitle({ title, description }: { title: string; description: string }) {
  const { t } = useI18n();
  return <div className="section-title"><div><span className="eyebrow">{t("Persisted comparison result")}</span><h2>{title}</h2><p>{description}</p></div></div>;
}

function Outcome({ value }: { value: string | undefined }) {
  const { t } = useI18n();
  if (!value) return <span className="muted">N/A</span>;
  return <span className={`status-tag status-${value}`}>{t(statusLabel(value))}</span>;
}

function displayStrategy(strategy: string, name: string, translate: (message: string) => string): string {
  if (name.includes("regularization")) return translate("PPC + regularization");
  return translate(strategyLabel(strategy));
}
