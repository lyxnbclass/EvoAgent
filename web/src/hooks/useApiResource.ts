import { useEffect, useState } from "react";
import { ApiRequestError, fetchJson } from "../api";

export type ApiResource<T> = {
  data: T | null;
  error: ApiRequestError | null;
  loading: boolean;
  retry: () => void;
};

export function useApiResource<T>(url: string): ApiResource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiRequestError | null>(null);
  const [loading, setLoading] = useState(true);
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setData(null);
    fetchJson<T>(url, { signal: controller.signal })
      .then((result) => setData(result))
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") {
          return;
        }
        setError(
          reason instanceof ApiRequestError
            ? reason
            : new ApiRequestError(0, "API_ERROR", "An unexpected error occurred.", {}),
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [url, retryCount]);

  return { data, error, loading, retry: () => setRetryCount((value) => value + 1) };
}
