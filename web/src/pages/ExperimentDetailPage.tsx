import { useEffect, useRef, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import type { CandidateListResponse, EventsResponse, ExperimentDetail, GenerationsResponse, TaskOutcomesResponse } from "../api";
import { exportUrl } from "../api";
import { LoadState } from "../components/LoadState";
import { MiniGenerationChart } from "../components/Charts";
import { RunControls } from "../components/RunControls";
import { useApiResource } from "../hooks/useApiResource";
import { compactHash, formatDate, formatNumber, formatPercent, statusLabel, strategyLabel } from "../format";
import { useI18n } from "../i18n";

export function ExperimentDetailPage() {
  const { t, language } = useI18n();
  const { experimentId = "" } = useParams();
  const base = `/api/v1/runs/${encodeURIComponent(experimentId)}`;
  const detailResource = useApiResource<ExperimentDetail>(`/api/v1/experiments/${encodeURIComponent(experimentId)}`);
  const generationsResource = useApiResource<GenerationsResponse>(`${base}/generations`);
  const candidatesResource = useApiResource<CandidateListResponse>(`${base}/candidates`);
  const tasksResource = useApiResource<TaskOutcomesResponse>(`${base}/tasks?page_size=500`);
  const eventsResource = useApiResource<EventsResponse>(`${base}/events`);
  const detail = detailResource.data;
  const previousStatus = useRef<string | null>(null);

  useEffect(() => {
    if (!detail) return;
    const previous = previousStatus.current;
    previousStatus.current = detail.status;
    if (
      previous === null
      || previous === detail.status
      || !["completed", "failed", "interrupted", "cancelled"].includes(detail.status)
    ) return;

    generationsResource.retry();
    candidatesResource.retry();
    tasksResource.retry();
    eventsResource.retry();
  }, [
    detail?.status,
    generationsResource.retry,
    candidatesResource.retry,
    tasksResource.retry,
    eventsResource.retry,
  ]);

  return (
    <section className="page-stack">
      <div className="breadcrumb"><Link to="/experiments">{t("Experiments")}</Link><span>/</span><span>{t("Run detail")}</span></div>
      <LoadState loading={detailResource.loading && detail === null} error={detailResource.error} retry={detailResource.retry}>
        {detail ? <>
          <div className="page-heading detail-heading">
            <div><div className="eyebrow">{detail.experiment_id}</div><h1>{detail.name}</h1><div className="heading-meta"><span>{t(detail.name.includes("regularization") ? "PPC + regularization" : strategyLabel(detail.strategy))}</span><span className={`mode-tag mode-${detail.mode.toLowerCase()}`}>{detail.mode}</span><span className={`status-tag status-${detail.status}`}>{t(statusLabel(detail.status))}</span></div></div>
            <div className="export-actions"><a className="button button-secondary" href={exportUrl(detail.experiment_id, "json")}>{t("Export JSON")}</a><a className="button button-secondary" href={exportUrl(detail.experiment_id, "csv")}>{t("Export CSV")}</a></div>
          </div>
          {detail.mode === "DEMO" && <div className="demo-banner"><strong>{t("DEMO data")}</strong><span>{t("Deterministic fixture behavior; this is not a real performance claim.")}</span></div>}
          <RunControls detail={detail} refreshExperiment={detailResource.retry} />
          {detail.last_error && <div className="state-card state-error"><strong>{t("Last recorded error")}</strong><p>{detail.last_error}</p></div>}
          <div className="hash-grid">
            <HashCard title={t("Run manifest hash")} value={detail.run_manifest_hash} />
            <HashCard title={t("Score comparability key")} value={detail.score_comparability_key} />
          </div>
          <div className="metric-grid">
            <MetricCard label={t("Gate score")} value={formatPercent(detail.gate_score.score)} detail={t("{{successes}}/{{count}} tasks · {{split}}", { successes: detail.gate_score.successes, count: detail.gate_score.task_count, split: t(detail.gate_score.split) })} />
            <MetricCard label={t("Generation")} value={`${detail.current_generation} / ${detail.budget.max_generations}`} detail={t("{{status}} · updated {{date}}", { status: t(statusLabel(detail.status)), date: formatDate(detail.updated_at, language) })} />
            <MetricCard label={t("Measured tokens")} value={detail.usage.input_tokens === null || detail.usage.output_tokens === null ? "N/A" : (detail.usage.input_tokens + detail.usage.output_tokens).toLocaleString()} detail={t("Budget {{count}}", { count: detail.budget.max_tokens.toLocaleString() })} />
            <MetricCard label={t("Wall time")} value={detail.usage.wall_seconds === null ? "N/A" : `${formatNumber(detail.usage.wall_seconds)} s`} detail={t("Budget {{count}}", { count: detail.budget.max_wall_seconds })} />
            <MetricCard label={t("Evaluation cost")} value={detail.usage.cost_usd === null ? "N/A" : `$${formatNumber(detail.usage.cost_usd, 4)}`} detail={t("Unavailable provider prices remain N/A")} />
            <MetricCard label={t("Budget reserve")} value={detail.usage.reserved_tokens.toLocaleString()} detail={t("{{policy}} policy · {{count}} per unknown result", { policy: t(detail.budget.unknown_token_policy), count: detail.budget.unknown_token_reserve.toLocaleString() })} />
          </div>
          <div className="content-grid">
            <section className="section-card section-wide"><SectionTitle eyebrow={t("Progress")} title={t("Gate score by generation")} action={<Link to={`/lineage/${encodeURIComponent(detail.experiment_id)}`}>{t("Open candidate lineage →")}</Link>} />
              <LoadState loading={generationsResource.loading} error={generationsResource.error} retry={generationsResource.retry} empty={Boolean(generationsResource.data && generationsResource.data.data.length === 0)} emptyTitle={t("No generation records")} emptyMessage={t("The API has not persisted any candidate generations for this experiment.")}>
                {generationsResource.data && <MiniGenerationChart generations={generationsResource.data.data} />}
              </LoadState>
            </section>
            <section className="section-card"><SectionTitle eyebrow={t("Frozen evaluation")} title={t("Run contract")} />
              <dl className="details-list"><DetailRow label={t("Dataset")} value={`${detail.dataset_id} · ${t("rev {{revision}}", { revision: detail.dataset_revision })}`} /><DetailRow label={t("Model")} value={`${detail.model_profile_id} / ${detail.model_id}`} /><DetailRow label={t("Evaluator")} value={`${detail.evaluator_id} v${detail.evaluator_version}`} /><DetailRow label={t("Metric")} value={`${detail.metric_id} v${detail.metric_version}`} /><DetailRow label={t("Seed")} value={String(detail.evaluation_seed)} /><DetailRow label={t("Split counts")} value={Object.entries(detail.split_counts).map(([key, value]) => `${key}: ${value}`).join(" · ")} /><DetailRow label={t("Sealed access")} value={detail.sealed_access} /></dl>
            </section>
            <section className="section-card section-wide"><SectionTitle eyebrow={t("Candidate records")} title={t("Generation outcomes")} />
              <LoadState loading={candidatesResource.loading} error={candidatesResource.error} retry={candidatesResource.retry} empty={Boolean(candidatesResource.data && candidatesResource.data.data.length === 0)} emptyTitle={t("No candidates recorded")} emptyMessage={t("Candidate records will appear here after an engine run persists them.")}>
                {candidatesResource.data && <div className="table-scroll"><table><thead><tr><th>{t("Generation")}</th><th>{t("Candidate")}</th><th>{t("Parent")}</th><th>{t("Status")}</th><th>{t("Gate")}</th><th>{t("Changed paths")}</th><th>{t("Decision")}</th></tr></thead><tbody>{candidatesResource.data.data.map((candidate) => <tr key={candidate.candidate_id}><td>{candidate.generation}</td><td className="mono">{compactHash(candidate.candidate_id)}</td><td className="mono">{candidate.parent_candidate_id ? compactHash(candidate.parent_candidate_id) : "—"}</td><td><span className={`status-tag status-${candidate.status}`}>{t(statusLabel(candidate.status))}</span></td><td>{formatPercent(candidate.gate_score.score)}<small className="muted">{candidate.gate_score.successes}/{candidate.gate_score.task_count}</small></td><td>{candidate.changed_paths.length ? candidate.changed_paths.join(", ") : t("No recorded file changes")}</td><td>{candidate.decision_reason ?? "—"}</td></tr>)}</tbody></table></div>}
              </LoadState>
            </section>
            <section className="section-card section-wide"><SectionTitle eyebrow={t("Certified task records")} title={t("Train and Gate outcomes")} />
              <LoadState loading={tasksResource.loading} error={tasksResource.error} retry={tasksResource.retry} empty={Boolean(tasksResource.data && tasksResource.data.data.length === 0)} emptyTitle={t("No Train or Gate task outcomes")} emptyMessage={t("Sealed task details are never returned by this read endpoint.")}>
                {tasksResource.data && <div className="table-scroll"><table><thead><tr><th>{t("Role")}</th><th>{t("Generation")}</th><th>{t("Candidate")}</th><th>{t("Task")}</th><th>{t("Outcome")}</th><th>{t("Wall time")}</th><th>{t("Input tokens")}</th><th>{t("Output tokens")}</th><th>{t("Cost")}</th></tr></thead><tbody>{tasksResource.data.data.map((task, index) => <tr key={`${task.candidate_id}-${task.role}-${task.source_kind}-${task.probe_index}-${task.task_id}-${index}`}><td><span className={`role-tag role-${task.role}`}>{task.role}</span><small className="muted">{task.source_kind}</small></td><td>{task.generation}</td><td className="mono">{compactHash(task.candidate_id)}</td><td className="mono">{task.task_id}</td><td><span className={`status-tag status-${task.outcome}`}>{t(statusLabel(task.outcome))}</span></td><td>{task.wall_seconds === null ? "N/A" : `${formatNumber(task.wall_seconds)} s`}</td><td>{task.input_tokens?.toLocaleString() ?? "N/A"}</td><td>{task.output_tokens?.toLocaleString() ?? "N/A"}</td><td>{task.cost_usd === null ? "N/A" : `$${formatNumber(task.cost_usd, 4)}`}</td></tr>)}</tbody></table></div>}
              </LoadState>
            </section>
            <section className="section-card section-wide"><SectionTitle eyebrow={t("Train traces and state changes")} title={t("Timeline")} />
              <LoadState loading={eventsResource.loading} error={eventsResource.error} retry={eventsResource.retry} empty={Boolean(eventsResource.data && eventsResource.data.data.length === 0)} emptyTitle={t("No trace events")} emptyMessage={t("No state changes or Train trace records were persisted.")}>
                {eventsResource.data && <ol className="timeline">{eventsResource.data.data.map((event) => <li key={event.event_id}><span className={`timeline-marker timeline-${event.kind}`} /><div><div className="timeline-heading"><strong>{event.kind === "state" ? `${t(event.from_state ?? "Start")} → ${t(event.to_state ?? "—")}` : `${t(event.stage_id ?? "Train")} · ${t(event.event_type ?? "trace")}`}</strong><span>{event.occurred_at ? formatDate(event.occurred_at, language) : t("Gen {{generation}}", { generation: event.generation })}</span></div>{event.observed_fact && <p>{event.observed_fact}</p>}{event.failure_category && <small>{t("Failure category: {{category}}", { category: t(event.failure_category) })}</small>}{(event.lesson_ids.length > 0 || event.evidence_refs.length > 0) && <small className="timeline-refs">{t("Lessons: {{items}} · Evidence refs: {{refs}}", { items: event.lesson_ids.join(", ") || t("none"), refs: event.evidence_refs.join(", ") || t("none") })}</small>}</div></li>)}</ol>}
              </LoadState>
            </section>
          </div>
        </> : null}
      </LoadState>
    </section>
  );
}

function HashCard({ title, value }: { title: string; value: string }) {
  return <div className="hash-card"><span>{title}</span><code title={value}>{compactHash(value)}</code></div>;
}

function MetricCard({ label, value, detail }: { label: string; value: string; detail: string }) {
  return <div className="metric-card"><span>{label}</span><strong>{value}</strong><small>{detail}</small></div>;
}

function SectionTitle({ eyebrow, title, action }: { eyebrow: string; title: string; action?: ReactNode }) {
  return <div className="section-title"><div><span className="eyebrow">{eyebrow}</span><h2>{title}</h2></div>{action}</div>;
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}
