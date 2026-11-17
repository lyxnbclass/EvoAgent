import type { ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import type { CandidateListResponse, EventsResponse, ExperimentDetail, GenerationsResponse, TaskOutcomesResponse } from "../api";
import { exportUrl } from "../api";
import { LoadState } from "../components/LoadState";
import { MiniGenerationChart } from "../components/Charts";
import { useApiResource } from "../hooks/useApiResource";
import { compactHash, formatDate, formatNumber, formatPercent, statusLabel, strategyLabel } from "../format";

export function ExperimentDetailPage() {
  const { experimentId = "" } = useParams();
  const base = `/api/v1/runs/${encodeURIComponent(experimentId)}`;
  const detailResource = useApiResource<ExperimentDetail>(`/api/v1/experiments/${encodeURIComponent(experimentId)}`);
  const generationsResource = useApiResource<GenerationsResponse>(`${base}/generations`);
  const candidatesResource = useApiResource<CandidateListResponse>(`${base}/candidates`);
  const tasksResource = useApiResource<TaskOutcomesResponse>(`${base}/tasks?page_size=500`);
  const eventsResource = useApiResource<EventsResponse>(`${base}/events`);
  const detail = detailResource.data;

  return (
    <section className="page-stack">
      <div className="breadcrumb"><Link to="/experiments">Experiments</Link><span>/</span><span>Run detail</span></div>
      <LoadState loading={detailResource.loading} error={detailResource.error} retry={detailResource.retry}>
        {detail ? <>
          <div className="page-heading detail-heading">
            <div><div className="eyebrow">{detail.experiment_id}</div><h1>{detail.name}</h1><div className="heading-meta"><span>{detail.name.includes("regularization") ? "PPC + regularization" : strategyLabel(detail.strategy)}</span><span className={`mode-tag mode-${detail.mode.toLowerCase()}`}>{detail.mode}</span><span className={`status-tag status-${detail.status}`}>{statusLabel(detail.status)}</span></div></div>
            <div className="export-actions"><a className="button button-secondary" href={exportUrl(detail.experiment_id, "json")}>Export JSON</a><a className="button button-secondary" href={exportUrl(detail.experiment_id, "csv")}>Export CSV</a></div>
          </div>
          {detail.mode === "DEMO" && <div className="demo-banner"><strong>DEMO data</strong><span>Deterministic fixture behavior; this is not a real performance claim.</span></div>}
          {detail.last_error && <div className="state-card state-error"><strong>Last recorded error</strong><p>{detail.last_error}</p></div>}
          <div className="hash-grid">
            <HashCard title="Run manifest hash" value={detail.run_manifest_hash} />
            <HashCard title="Score comparability key" value={detail.score_comparability_key} />
          </div>
          <div className="metric-grid">
            <MetricCard label="Gate score" value={formatPercent(detail.gate_score.score)} detail={`${detail.gate_score.successes}/${detail.gate_score.task_count} tasks · ${detail.gate_score.split}`} />
            <MetricCard label="Generation" value={`${detail.current_generation} / ${detail.budget.max_generations}`} detail={`${detail.status.replaceAll("_", " ")} · updated ${formatDate(detail.updated_at)}`} />
            <MetricCard label="Measured tokens" value={detail.usage.input_tokens === null || detail.usage.output_tokens === null ? "N/A" : (detail.usage.input_tokens + detail.usage.output_tokens).toLocaleString()} detail={`Budget ${detail.budget.max_tokens.toLocaleString()}`} />
            <MetricCard label="Wall time" value={detail.usage.wall_seconds === null ? "N/A" : `${formatNumber(detail.usage.wall_seconds)} s`} detail={`Budget ${detail.budget.max_wall_seconds} s`} />
            <MetricCard label="Evaluation cost" value={detail.usage.cost_usd === null ? "N/A" : `$${formatNumber(detail.usage.cost_usd, 4)}`} detail="Unavailable provider prices remain N/A" />
            <MetricCard label="Budget reserve" value={detail.usage.reserved_tokens.toLocaleString()} detail={`${detail.budget.unknown_token_policy} policy · ${detail.budget.unknown_token_reserve.toLocaleString()} per unknown result`} />
          </div>
          <div className="content-grid">
            <section className="section-card section-wide"><SectionTitle eyebrow="Progress" title="Gate score by generation" action={<Link to={`/lineage/${encodeURIComponent(detail.experiment_id)}`}>Open candidate lineage →</Link>} />
              <LoadState loading={generationsResource.loading} error={generationsResource.error} retry={generationsResource.retry} empty={Boolean(generationsResource.data && generationsResource.data.data.length === 0)} emptyTitle="No generation records" emptyMessage="The API has not persisted any candidate generations for this experiment.">
                {generationsResource.data && <MiniGenerationChart generations={generationsResource.data.data} />}
              </LoadState>
            </section>
            <section className="section-card"><SectionTitle eyebrow="Frozen evaluation" title="Run contract" />
              <dl className="details-list"><DetailRow label="Dataset" value={`${detail.dataset_id} · rev ${detail.dataset_revision}`} /><DetailRow label="Model" value={`${detail.model_profile_id} / ${detail.model_id}`} /><DetailRow label="Evaluator" value={`${detail.evaluator_id} v${detail.evaluator_version}`} /><DetailRow label="Metric" value={`${detail.metric_id} v${detail.metric_version}`} /><DetailRow label="Seed" value={String(detail.evaluation_seed)} /><DetailRow label="Split counts" value={Object.entries(detail.split_counts).map(([key, value]) => `${key}: ${value}`).join(" · ")} /><DetailRow label="Sealed access" value={detail.sealed_access} /></dl>
            </section>
            <section className="section-card section-wide"><SectionTitle eyebrow="Candidate records" title="Generation outcomes" />
              <LoadState loading={candidatesResource.loading} error={candidatesResource.error} retry={candidatesResource.retry} empty={Boolean(candidatesResource.data && candidatesResource.data.data.length === 0)} emptyTitle="No candidates recorded" emptyMessage="Candidate records will appear here after an engine run persists them.">
                {candidatesResource.data && <div className="table-scroll"><table><thead><tr><th>Generation</th><th>Candidate</th><th>Parent</th><th>Status</th><th>Gate</th><th>Changed paths</th><th>Decision</th></tr></thead><tbody>{candidatesResource.data.data.map((candidate) => <tr key={candidate.candidate_id}><td>{candidate.generation}</td><td className="mono">{compactHash(candidate.candidate_id)}</td><td className="mono">{candidate.parent_candidate_id ? compactHash(candidate.parent_candidate_id) : "—"}</td><td><span className={`status-tag status-${candidate.status}`}>{statusLabel(candidate.status)}</span></td><td>{formatPercent(candidate.gate_score.score)}<small className="muted">{candidate.gate_score.successes}/{candidate.gate_score.task_count}</small></td><td>{candidate.changed_paths.length ? candidate.changed_paths.join(", ") : "No recorded file changes"}</td><td>{candidate.decision_reason ?? "—"}</td></tr>)}</tbody></table></div>}
              </LoadState>
            </section>
            <section className="section-card section-wide"><SectionTitle eyebrow="Certified task records" title="Train and Gate outcomes" />
              <LoadState loading={tasksResource.loading} error={tasksResource.error} retry={tasksResource.retry} empty={Boolean(tasksResource.data && tasksResource.data.data.length === 0)} emptyTitle="No Train or Gate task outcomes" emptyMessage="Sealed task details are never returned by this read endpoint.">
                {tasksResource.data && <div className="table-scroll"><table><thead><tr><th>Role</th><th>Generation</th><th>Candidate</th><th>Task</th><th>Outcome</th><th>Wall time</th><th>Input tokens</th><th>Output tokens</th><th>Cost</th></tr></thead><tbody>{tasksResource.data.data.map((task, index) => <tr key={`${task.candidate_id}-${task.role}-${task.source_kind}-${task.probe_index}-${task.task_id}-${index}`}><td><span className={`role-tag role-${task.role}`}>{task.role}</span><small className="muted">{task.source_kind}</small></td><td>{task.generation}</td><td className="mono">{compactHash(task.candidate_id)}</td><td className="mono">{task.task_id}</td><td><span className={`status-tag status-${task.outcome}`}>{statusLabel(task.outcome)}</span></td><td>{task.wall_seconds === null ? "N/A" : `${formatNumber(task.wall_seconds)} s`}</td><td>{task.input_tokens?.toLocaleString() ?? "N/A"}</td><td>{task.output_tokens?.toLocaleString() ?? "N/A"}</td><td>{task.cost_usd === null ? "N/A" : `$${formatNumber(task.cost_usd, 4)}`}</td></tr>)}</tbody></table></div>}
              </LoadState>
            </section>
            <section className="section-card section-wide"><SectionTitle eyebrow="Train traces and state changes" title="Timeline" />
              <LoadState loading={eventsResource.loading} error={eventsResource.error} retry={eventsResource.retry} empty={Boolean(eventsResource.data && eventsResource.data.data.length === 0)} emptyTitle="No trace events" emptyMessage="No state changes or Train trace records were persisted.">
                {eventsResource.data && <ol className="timeline">{eventsResource.data.data.map((event) => <li key={event.event_id}><span className={`timeline-marker timeline-${event.kind}`} /><div><div className="timeline-heading"><strong>{event.kind === "state" ? `${event.from_state ?? "Start"} → ${event.to_state}` : `${event.stage_id ?? "Train"} · ${event.event_type ?? "trace"}`}</strong><span>{event.occurred_at ? formatDate(event.occurred_at) : `Generation ${event.generation}`}</span></div>{event.observed_fact && <p>{event.observed_fact}</p>}{event.failure_category && <small>Failure category: {event.failure_category}</small>}{(event.lesson_ids.length > 0 || event.evidence_refs.length > 0) && <small className="timeline-refs">Lessons: {event.lesson_ids.join(", ") || "none"} · Evidence refs: {event.evidence_refs.join(", ") || "none"}</small>}</div></li>)}</ol>}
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
