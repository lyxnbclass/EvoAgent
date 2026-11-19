import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import type { CandidateListResponse, EventsResponse, ExperimentDetail } from "../api";
import { LoadState } from "../components/LoadState";
import { useApiResource } from "../hooks/useApiResource";
import { compactHash, formatDate, formatPercent, statusLabel, strategyLabel } from "../format";
import { useI18n } from "../i18n";

export function LineagePage() {
  const { t, language } = useI18n();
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
      <div className="breadcrumb"><Link to={`/experiments/${encodeURIComponent(experimentId)}`}>{t("Experiment detail")}</Link><span>/</span><span>{t("Candidate lineage")}</span></div>
      <LoadState loading={detail.loading} error={detail.error} retry={detail.retry}>
        {detail.data && <div className="page-heading"><div><div className="eyebrow">{detail.data.experiment_id} · {detail.data.mode}</div><h1>{t("Candidate lineage")}</h1><p>{detail.data.name} · {t(detail.data.name.includes("regularization") ? "PPC + regularization" : strategyLabel(detail.data.strategy))}</p></div><Link className="button button-secondary" to={`/experiments/${encodeURIComponent(experimentId)}`}>{t("Back to run detail")}</Link></div>}
      </LoadState>
      {detail.data?.mode === "DEMO" && <div className="demo-banner"><strong>{t("DEMO lineage")}</strong><span>{t("Fixture candidates and outcomes are synthetic.")}</span></div>}
      <LoadState loading={candidates.loading} error={candidates.error} retry={candidates.retry} empty={Boolean(candidates.data && candidateRows.length === 0)}>
        {candidates.data && <div className="lineage-layout">
          <section className="section-card lineage-tree"><div className="section-title"><div><span className="eyebrow">{t("Version graph")}</span><h2>{t("Parent and child candidates")}</h2><p>{t("Every edge comes from persisted parent_candidate_id.")}</p></div><span className="selection-count">{t("{{count}} candidates", { count: candidateRows.length })}</span></div>
            <div className="lineage-nodes">{candidateRows.slice().sort((a, b) => a.generation - b.generation || a.candidate_id.localeCompare(b.candidate_id)).map((candidate) => <button type="button" className={`lineage-node ${selected?.candidate_id === candidate.candidate_id ? "lineage-node-selected" : ""}`} key={candidate.candidate_id} onClick={() => setSelectedId(candidate.candidate_id)}>
              <span className={`lineage-status status-${candidate.status}`} aria-hidden="true" />
              <span className="lineage-node-main"><strong>{t("Gen {{generation}} · {{id}}", { generation: candidate.generation, id: compactHash(candidate.candidate_id) })}</strong><small>{candidate.parent_candidate_id ? t("Parent {{id}}", { id: compactHash(candidate.parent_candidate_id) }) : t("Root candidate")}</small><small>{t("{{count}} child candidates", { count: children.get(candidate.candidate_id) ?? 0 })}</small></span>
              <span className="lineage-node-score">{formatPercent(candidate.gate_score.score)}<small>{t("{{successes}}/{{total}} Gate", { successes: candidate.gate_score.successes, total: candidate.gate_score.task_count })}</small></span>
              <span className={`status-tag status-${candidate.status}`}>{t(statusLabel(candidate.status))}</span>
            </button>)}</div>
            <div className="lineage-legend"><span><i className="legend-dot status-accepted" />{t("Accepted")}</span><span><i className="legend-dot status-rejected" />{t("Rejected")}</span><span><i className="legend-dot status-evaluated" />{t("Evaluated")}</span><span>{t("Rejected candidates remain visible as records; they are not treated as adopted parents.")}</span></div>
          </section>
          <section className="section-card candidate-inspector"><div className="section-title"><div><span className="eyebrow">{t("Selected version")}</span><h2>{t("Candidate record")}</h2></div></div>
            <LoadState loading={candidates.loading} error={candidates.error} retry={candidates.retry} empty={!selected}>
              {selected && <>
                <div className="candidate-inspector-header"><code title={selected.candidate_id}>{selected.candidate_id}</code><span className={`status-tag status-${selected.status}`}>{t(statusLabel(selected.status))}</span></div>
                <dl className="details-list"><DetailRow label={t("Generation")} value={String(selected.generation)} /><DetailRow label={t("Parent")} value={selected.parent_candidate_id ?? t("Root candidate")} /><DetailRow label={t("Certified Gate score")} value={`${formatPercent(selected.gate_score.score)} · ${selected.gate_score.successes}/${selected.gate_score.task_count}`} /><DetailRow label={t("Commit identity")} value={selected.git_commit ?? t("Unavailable")} /><DetailRow label={t("Tree identity")} value={selected.git_tree_id ?? t("Unavailable")} /><DetailRow label={t("Diff digest")} value={selected.diff_digest ?? t("Unavailable")} /></dl>
                <div className="inspector-block"><h3>{t("Permitted changed paths")}</h3>{selected.changed_paths.length ? <ul className="path-list">{selected.changed_paths.map((path) => <li key={path}><code>{path}</code></li>)}</ul> : <p className="muted">{t("No changed paths recorded.")}</p>}</div>
                <div className="inspector-block"><h3>{t("Decision")}</h3><p>{selected.decision_reason ?? t("No decision reason recorded.")}</p></div>
                <div className="inspector-block"><h3>{t("Train evidence references")}</h3>{selectedEvents.length ? <ul className="evidence-list">{selectedEvents.map((event) => <li key={event.event_id}><strong>{event.stage_id ?? "Train"} · {event.event_type ?? "trace"}</strong>{event.observed_fact && <p>{event.observed_fact}</p>}{event.lesson_ids.length > 0 && <small>{t("Lessons: {{items}}", { items: event.lesson_ids.join(", ") })}</small>}{event.evidence_refs.length > 0 && <small>{t("Evidence IDs: {{items}}", { items: event.evidence_refs.join(", ") })}</small>}</li>)}</ul> : <p className="muted">{t("No Train trace references were recorded for this candidate.")}</p>}</div>
              </>}
            </LoadState>
          </section>
          <section className="section-card section-wide"><div className="section-title"><div><span className="eyebrow">{t("Timeline")}</span><h2>{t("Run events")}</h2><p>{t("Observed facts and Train lessons are included when persisted; sealed task details are not returned.")}</p></div></div>
            <LoadState loading={events.loading} error={events.error} retry={events.retry} empty={Boolean(events.data && events.data.data.length === 0)}>
              {events.data && <ol className="timeline">{events.data.data.map((event) => <li key={event.event_id}><span className={`timeline-marker timeline-${event.kind}`} /><div><div className="timeline-heading"><strong>{event.kind === "state" ? `${t(event.from_state ?? "Start")} → ${t(event.to_state ?? "—")}` : `${t(event.stage_id ?? "Train")} · ${t(event.event_type ?? "trace")}`}</strong><span>{event.occurred_at ? formatDate(event.occurred_at, language) : t("Gen {{generation}}", { generation: event.generation })}</span></div>{event.candidate_id && <button className="inline-link" type="button" onClick={() => setSelectedId(event.candidate_id)}>{compactHash(event.candidate_id)}</button>}{event.observed_fact && <p>{event.observed_fact}</p>}</div></li>)}</ol>}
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
