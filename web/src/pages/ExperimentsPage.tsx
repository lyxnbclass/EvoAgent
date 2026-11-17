import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { ExperimentListResponse } from "../api";
import { useApiResource } from "../hooks/useApiResource";
import { formatDate, formatPercent, statusLabel, strategyLabel } from "../format";
import { LoadState } from "../components/LoadState";

export function ExperimentsPage() {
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
        <div><div className="eyebrow">Evaluation records</div><h1>Experiments</h1><p>Persisted runs from the local EvoAgent engine.</p></div>
        <span className="mode-pill">Read only · M5a</span>
      </div>
      <div className="filter-panel" aria-label="Experiment filters">
        <label className="search-field">Search by name or ID<input aria-label="Search experiments" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search experiments…" /></label>
        <label>Status<select value={status} onChange={(event) => setStatus(event.target.value)}><option value="all">All statuses</option>{options.statuses.map((value) => <option key={value} value={value}>{statusLabel(value)}</option>)}</select></label>
        <label>Strategy<select value={strategy} onChange={(event) => setStrategy(event.target.value)}><option value="all">All strategies</option>{options.strategies.map((value) => <option key={value} value={value}>{strategyLabel(value)}</option>)}</select></label>
        <label>Dataset<select value={dataset} onChange={(event) => setDataset(event.target.value)}><option value="all">All datasets</option>{options.datasets.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
      </div>
      <LoadState loading={resource.loading} error={resource.error} retry={resource.retry} empty={Boolean(resource.data && experiments.length === 0)} emptyTitle="No persisted experiments yet" emptyMessage="Run the deterministic DEMO command, then refresh this page.">
        {filtered.length === 0 ? (
          <div className="state-card state-empty"><strong>No experiments match these filters</strong><p>Clear a filter or use a different search term.</p></div>
        ) : (
          <div className="table-panel"><div className="table-heading"><div><h2>Run history</h2><span>{filtered.length} of {resource.data?.total ?? filtered.length} records</span></div><Link className="button button-primary" to="/compare">Compare completed runs</Link></div>
            <div className="table-scroll"><table><thead><tr><th>Created</th><th>Experiment</th><th>Strategy</th><th>Dataset / split</th><th>Model</th><th>Generation</th><th>Status</th><th>Gate score</th><th>Mode</th></tr></thead>
              <tbody>{filtered.map((item) => <tr key={item.experiment_id}>
                <td className="nowrap">{formatDate(item.created_at)}</td>
                <td><Link className="record-link" to={`/experiments/${encodeURIComponent(item.experiment_id)}`}>{item.name}</Link><small className="mono muted">{item.experiment_id}</small></td>
                <td>{item.name.includes("regularization") ? "PPC + regularization" : strategyLabel(item.strategy)}</td>
                <td>{item.dataset_id}<small className="muted">rev {item.dataset_revision}</small></td>
                <td>{item.model_profile_id}<small className="muted">{item.model_id}</small></td>
                <td>{item.current_generation}</td>
                <td><span className={`status-tag status-${item.status}`}>{statusLabel(item.status)}</span></td>
                <td><strong>{formatPercent(item.latest_gate_score.score)}</strong><small className="muted">{item.latest_gate_score.successes}/{item.latest_gate_score.task_count} Gate</small></td>
                <td><span className={`mode-tag mode-${item.mode.toLowerCase()}`}>{item.mode}</span></td>
              </tr>)}</tbody>
            </table></div>
          </div>
        )}
      </LoadState>
      <p className="footnote">Scores and run state are read from SQLite through the local API. Usage details and budget reserve are available in each record.</p>
    </section>
  );
}
