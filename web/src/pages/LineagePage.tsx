import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import type { CandidateListResponse, EventsResponse, ExperimentDetail } from "../api";
import { LoadState } from "../components/LoadState";
import { useApiResource } from "../hooks/useApiResource";
import { compactHash, formatDate, formatPercent, statusLabel, strategyLabel } from "../format";

export function LineagePage() {
  const { experimentId = "" } = useParams();
  const base = `/api/v1/runs/${encodeURIComponent(experimentId)}`;
  const detail = useApiResource<ExperimentDetail>(`/api/v1/experiments/${encodeURIComponent(experimentId)}`);
  const candidates = useApiResource<CandidateListResponse>(`${base}/candidates`);
  const events = useApiResource<EventsResponse>(`${base}/events`);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const candidateRows = candidates.data?.data ?? [];
  const selected = candidateRows.find((candidate) => candidate.candidate_id === selectedId) ?? candidateRows[0];
  const children = useMemo(() => {
    const counts = new Map<string, number>();
    for (const candidate of candidateRows) {
      if (candidate.parent_candidate_id) counts.set(candidate.parent_candidate_id, (counts.get(candidate.parent_candidate_id) ?? 0) + 1);
    }
    return counts;
  }, [candidateRows]);
  const selectedEvents = (events.data?.data ?? []).filter((event) => event.candidate_id === selected?.candidate_id && event.kind === "trace");

  return (
    <section className="page-stack">
      <div className="breadcrumb"><Link to={`/experiments/${encodeURIComponent(experimentId)}`}>Experiment detail</Link><span>/</span><span>Candidate lineage</span></div>
      <LoadState loading={detail.loading} error={detail.error} retry={detail.retry}>
        {detail.data && <div className="page-heading"><div><div className="eyebrow">{detail.data.experiment_id} · {detail.data.mode}</div><h1>Candidate lineage</h1><p>{detail.data.name} · {detail.data.name.includes("regularization") ? "PPC + regularization" : strategyLabel(detail.data.strategy)}</p></div><Link className="button button-secondary" to={`/experiments/${encodeURIComponent(experimentId)}`}>Back to run detail</Link></div>}
      </LoadState>
      {detail.data?.mode === "DEMO" && <div className="demo-banner"><strong>DEMO lineage</strong><span>Fixture candidates and outcomes are synthetic.</span></div>}
      <LoadState loading={candidates.loading} error={candidates.error} retry={candidates.retry} empty={Boolean(candidates.data && candidateRows.length === 0)}>
        {candidates.data && <div className="lineage-layout">
          <section className="section-card lineage-tree"><div className="section-title"><div><span className="eyebrow">Version graph</span><h2>Parent and child candidates</h2><p>Every edge comes from persisted parent_candidate_id.</p></div><span className="selection-count">{candidateRows.length} candidates</span></div>
            <div className="lineage-nodes">{candidateRows.slice().sort((a, b) => a.generation - b.generation || a.candidate_id.localeCompare(b.candidate_id)).map((candidate) => <button type="button" className={`lineage-node ${selected?.candidate_id === candidate.candidate_id ? "lineage-node-selected" : ""}`} key={candidate.candidate_id} onClick={() => setSelectedId(candidate.candidate_id)}>
              <span className={`lineage-status status-${candidate.status}`} aria-hidden="true" />
              <span className="lineage-node-main"><strong>Gen {candidate.generation} · {compactHash(candidate.candidate_id)}</strong><small>{candidate.parent_candidate_id ? `Parent ${compactHash(candidate.parent_candidate_id)}` : "Root candidate"}</small><small>{children.get(candidate.candidate_id) ?? 0} child candidates</small></span>
              <span className="lineage-node-score">{formatPercent(candidate.gate_score.score)}<small>{candidate.gate_score.successes}/{candidate.gate_score.task_count} Gate</small></span>
              <span className={`status-tag status-${candidate.status}`}>{statusLabel(candidate.status)}</span>
            </button>)}</div>
            <div className="lineage-legend"><span><i className="legend-dot status-accepted" />Accepted</span><span><i className="legend-dot status-rejected" />Rejected</span><span><i className="legend-dot status-evaluated" />Evaluated</span><span>Rejected candidates remain visible as records; they are not treated as adopted parents.</span></div>
          </section>
          <section className="section-card candidate-inspector"><div className="section-title"><div><span className="eyebrow">Selected version</span><h2>Candidate record</h2></div></div>
            <LoadState loading={candidates.loading} error={candidates.error} retry={candidates.retry} empty={!selected}>
              {selected && <>
                <div className="candidate-inspector-header"><code title={selected.candidate_id}>{selected.candidate_id}</code><span className={`status-tag status-${selected.status}`}>{statusLabel(selected.status)}</span></div>
                <dl className="details-list"><DetailRow label="Generation" value={String(selected.generation)} /><DetailRow label="Parent" value={selected.parent_candidate_id ?? "Root candidate"} /><DetailRow label="Certified Gate score" value={`${formatPercent(selected.gate_score.score)} · ${selected.gate_score.successes}/${selected.gate_score.task_count}`} /><DetailRow label="Commit identity" value={selected.git_commit ?? "Unavailable"} /><DetailRow label="Tree identity" value={selected.git_tree_id ?? "Unavailable"} /><DetailRow label="Diff digest" value={selected.diff_digest ?? "Unavailable"} /></dl>
                <div className="inspector-block"><h3>Permitted changed paths</h3>{selected.changed_paths.length ? <ul className="path-list">{selected.changed_paths.map((path) => <li key={path}><code>{path}</code></li>)}</ul> : <p className="muted">No changed paths recorded.</p>}</div>
                <div className="inspector-block"><h3>Decision</h3><p>{selected.decision_reason ?? "No decision reason recorded."}</p></div>
                <div className="inspector-block"><h3>Train evidence references</h3>{selectedEvents.length ? <ul className="evidence-list">{selectedEvents.map((event) => <li key={event.event_id}><strong>{event.stage_id ?? "Train"} · {event.event_type ?? "trace"}</strong>{event.observed_fact && <p>{event.observed_fact}</p>}{event.lesson_ids.length > 0 && <small>Lessons: {event.lesson_ids.join(", ")}</small>}{event.evidence_refs.length > 0 && <small>Evidence IDs: {event.evidence_refs.join(", ")}</small>}</li>)}</ul> : <p className="muted">No Train trace references were recorded for this candidate.</p>}</div>
              </>}
            </LoadState>
          </section>
          <section className="section-card section-wide"><div className="section-title"><div><span className="eyebrow">Timeline</span><h2>Run events</h2><p>Observed facts and Train lessons are included when persisted; sealed task details are not returned.</p></div></div>
            <LoadState loading={events.loading} error={events.error} retry={events.retry} empty={Boolean(events.data && events.data.data.length === 0)}>
              {events.data && <ol className="timeline">{events.data.data.map((event) => <li key={event.event_id}><span className={`timeline-marker timeline-${event.kind}`} /><div><div className="timeline-heading"><strong>{event.kind === "state" ? `${event.from_state ?? "Start"} → ${event.to_state}` : `${event.stage_id ?? "Train"} · ${event.event_type ?? "trace"}`}</strong><span>{event.occurred_at ? formatDate(event.occurred_at) : `Generation ${event.generation}`}</span></div>{event.candidate_id && <button className="inline-link" type="button" onClick={() => setSelectedId(event.candidate_id)}>{compactHash(event.candidate_id)}</button>}{event.observed_fact && <p>{event.observed_fact}</p>}</div></li>)}</ol>}
            </LoadState>
          </section>
        </div>}
      </LoadState>
    </section>
  );
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}
