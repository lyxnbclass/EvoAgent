import type { ReactNode } from "react";
import type { ApiRequestError } from "../api";

type LoadStateProps = {
  loading: boolean;
  error: ApiRequestError | null;
  retry: () => void;
  empty?: boolean;
  emptyTitle?: string;
  emptyMessage?: string;
  children: ReactNode;
};

export function LoadState({ loading, error, retry, empty = false, emptyTitle = "No records to display", emptyMessage = "There is no persisted data available for this view.", children }: LoadStateProps) {
  if (loading) {
    return (
      <div className="state-card" role="status" aria-live="polite">
        <span className="spinner" aria-hidden="true" />
        <span>Loading persisted experiment data…</span>
      </div>
    );
  }
  if (error) {
    const differingFields = error.details.differing_fields;
    const fields = Array.isArray(differingFields)
      ? differingFields.filter((item): item is string => typeof item === "string")
      : [];
    return (
      <div className="state-card state-error" role="alert">
        <div>
          <strong>{error.message}</strong>
          {fields.length > 0 && (
            <p>Different evaluation fields: {fields.join(", ")}</p>
          )}
          {error.code && <small>API code: {error.code}</small>}
        </div>
        <button className="button button-secondary" onClick={retry} type="button">
          Retry
        </button>
      </div>
    );
  }
  if (empty) {
    return (
      <div className="state-card state-empty">
        <strong>{emptyTitle}</strong>
        <p>{emptyMessage}</p>
      </div>
    );
  }
  return children;
}
