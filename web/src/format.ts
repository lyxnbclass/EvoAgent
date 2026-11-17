import type { ScoreSummary } from "./api";

export function formatScore(score: ScoreSummary): string {
  return score.score === null ? "N/A" : `${(score.score * 100).toFixed(1)}%`;
}

export function formatPercent(value: number | null): string {
  return value === null ? "N/A" : `${(value * 100).toFixed(1)}%`;
}

export function formatNumber(value: number | null, digits = 2): string {
  return value === null ? "N/A" : value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

export function compactHash(value: string): string {
  return value.length > 25 ? `${value.slice(0, 17)}…${value.slice(-6)}` : value;
}

export function formatDate(value: string, language: "en" | "zh" = "en"): string {
  const date = new Date(value);
  return Number.isNaN(date.valueOf())
    ? value
    : new Intl.DateTimeFormat(language === "zh" ? "zh-CN" : "en-US", { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export function strategyLabel(strategy: string): string {
  if (strategy === "hill_climb") return "Hill Climb";
  if (strategy === "ppc") return "PPC";
  return strategy;
}

export function statusLabel(status: string): string {
  return status.replaceAll("_", " ");
}
