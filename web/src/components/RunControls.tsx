import { useEffect, useRef, useState } from "react";
import {
  ApiRequestError,
  cancelRun,
  resumeRun,
  startRun,
  type ExperimentDetail,
  type JobView,
} from "../api";
import { formatDate, statusLabel } from "../format";
import { useI18n } from "../i18n";
import { useApiResource } from "../hooks/useApiResource";

type Operation = "run" | "resume";

export function RunControls({
  detail,
  refreshExperiment,
}: {
  detail: ExperimentDetail;
  refreshExperiment: () => void;
}) {
  const { t, language } = useI18n();
  const [pending, setPending] = useState<Operation | "cancel" | null>(null);
  const [error, setError] = useState<ApiRequestError | null>(null);
  const [jobIdOverride, setJobIdOverride] = useState<string | null>(null);
  const idempotencyKeys = useRef<Record<Operation, string | null>>({ run: null, resume: null });
  const jobId = detail.latest_job?.job_id ?? jobIdOverride;
  const jobResource = useApiResource<JobView>(
    jobId ? `/api/v1/jobs/${encodeURIComponent(jobId)}` : null,
  );
  const job = jobResource.data ?? detail.latest_job;
  const jobIsActive = job !== null
    && ["queued", "running", "cancel_requested"].includes(job.status);
  const canStart = detail.status === "initialized" && !jobIsActive;
  const canResume = detail.status === "interrupted" && !jobIsActive;
  const canCancel = job !== null && ["queued", "running"].includes(job.status);

  useEffect(() => {
    if (!jobIsActive) return;
    const timer = window.setInterval(jobResource.retry, 2_000);
    return () => window.clearInterval(timer);
  }, [jobIsActive, jobResource.retry]);

  useEffect(() => {
    if (job && ["completed", "failed", "cancelled", "interrupted"].includes(job.status)) {
      refreshExperiment();
    }
  }, [job?.job_id, job?.status, refreshExperiment]);

  async function run(operation: Operation) {
    if (pending) return;
    setPending(operation);
    setError(null);
    const key = idempotencyKeys.current[operation] ?? createIdempotencyKey();
    idempotencyKeys.current[operation] = key;
    try {
      const accepted = operation === "run"
        ? await startRun(detail.experiment_id, key)
        : await resumeRun(detail.experiment_id, key);
      idempotencyKeys.current[operation] = null;
      setJobIdOverride(accepted.job_id);
      refreshExperiment();
    } catch (reason: unknown) {
      setError(asApiError(reason));
    } finally {
      setPending(null);
    }
  }

  async function cancel() {
    if (pending || !window.confirm(t("Request cancellation at the next safe checkpoint?"))) return;
    setPending("cancel");
    setError(null);
    try {
      const updated = await cancelRun(detail.experiment_id);
      setJobIdOverride(updated.job_id);
      jobResource.retry();
      refreshExperiment();
    } catch (reason: unknown) {
      setError(asApiError(reason));
    } finally {
      setPending(null);
    }
  }

  const phase = job && typeof job.progress.phase === "string"
    ? job.progress.phase
    : job?.stage_checkpoint;
  const generation = job && typeof job.progress.generation === "number"
    ? job.progress.generation
    : null;

  return (
    <section className="section-card run-controls" aria-label={t("Run controls and durable status")}>
      <div className="section-title"><div><span className="eyebrow">{t("SQLite job queue")}</span><h2>{t("Run controls")}</h2></div>
        {job && <span className={`status-tag status-${job.status}`}>{t(statusLabel(job.status))}</span>}
      </div>
      <div className="run-control-body">
        <div className="run-job-info">
          {job ? <>
            <strong>{t("Persisted job")}</strong>
            <code>{job.job_id}</code>
            <span>{t("Attempt {{count}}", { count: job.attempt_number })}{phase ? ` · ${t(phase)}` : ""}{generation === null ? "" : ` · ${t("Generation {{count}}", { count: generation })}`}</span>
            {job.heartbeat_at && <small>{t("Last heartbeat {{date}}", { date: formatDate(job.heartbeat_at, language) })}</small>}
            {job.error && <small className="run-job-error">{t(job.error)}</small>}
          </> : <span>{t("No run job has been queued for this experiment yet.")}</span>}
          {jobResource.error && <small className="run-job-error">{t(jobResource.error.message)} <button className="text-button" type="button" onClick={jobResource.retry}>{t("Retry")}</button></small>}
        </div>
        <div className="run-control-actions">
          {canStart && <button className="button button-primary" type="button" disabled={pending !== null} onClick={() => void run("run")}>{pending === "run" ? t("Queueing…") : t("Start DEMO run")}</button>}
          {canResume && <button className="button button-primary" type="button" disabled={pending !== null} onClick={() => void run("resume")}>{pending === "resume" ? t("Queueing…") : t("Resume run")}</button>}
          {canCancel && <button className="button button-danger" type="button" disabled={pending !== null} onClick={() => void cancel()}>{pending === "cancel" ? t("Requesting cancellation…") : t("Cancel run")}</button>}
          {job?.status === "cancel_requested" && <span className="muted">{t("Cancellation will apply at the next safe checkpoint.")}</span>}
          {jobIsActive && <small>{t("Progress is read from the persisted worker job; the single worker runs one job at a time.")}</small>}
        </div>
      </div>
      {error && <div className="notice notice-error" role="alert"><strong>{t(error.message)}</strong><small>{t("API code: {{code}}", { code: error.code })}</small></div>}
    </section>
  );
}

function createIdempotencyKey(): string {
  return globalThis.crypto.randomUUID();
}

function asApiError(reason: unknown): ApiRequestError {
  return reason instanceof ApiRequestError
    ? reason
    : new ApiRequestError(0, "API_ERROR", "An unexpected error occurred.", {});
}
