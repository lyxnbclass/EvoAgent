import type { ReactNode } from "react";
import type { ApiRequestError } from "../api";
import { useI18n } from "../i18n";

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
  const { t } = useI18n();
  if (loading) {
    return (
      <div className="state-card" role="status" aria-live="polite">
        <span className="spinner" aria-hidden="true" />
        <span>{t("Loading persisted experiment data…")}</span>
      </div>
    );
  }
  if (error) {
    const differingFields = error.details.differing_fields;
    const fields = Array.isArray(differingFields)
      ? differingFields.filter((item): item is string => typeof item === "string")
      : [];
    const message = error.message.startsWith("Request failed (")
      ? t("Request failed ({{status}}).", { status: error.status })
      : t(error.message);
    return (
      <div className="state-card state-error" role="alert">
        <div>
          <strong>{message}</strong>
          {fields.length > 0 && (
            <p>{t("Different evaluation fields: {{fields}}", { fields: fields.join(", ") })}</p>
          )}
          {error.code && <small>{t("API code: {{code}}", { code: error.code })}</small>}
        </div>
        <button className="button button-secondary" onClick={retry} type="button">
          {t("Retry")}
        </button>
      </div>
    );
  }
  if (empty) {
    return (
      <div className="state-card state-empty">
        <strong>{t(emptyTitle)}</strong>
        <p>{t(emptyMessage)}</p>
      </div>
    );
  }
  return children;
}
