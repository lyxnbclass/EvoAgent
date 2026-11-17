import type { ComparisonRun, Generation } from "../api";
import { formatPercent, strategyLabel } from "../format";
import { useI18n } from "../i18n";

type ScoreBarsProps = { runs: ComparisonRun[] };

export function ScoreBars({ runs }: ScoreBarsProps) {
  const { t } = useI18n();
  return (
    <div className="score-bars" role="img" aria-label={t("Certified Gate pass rates by strategy")}>
      {runs.map((run) => {
        const score = run.gate_score.score;
        return (
          <div className="score-bar-item" key={run.run_id}>
            <div className="score-bar-value">{formatPercent(score)}</div>
            <div className="score-bar-track" aria-hidden="true">
              {score !== null && (
                <span className="score-bar-fill" style={{ height: `${Math.max(0, Math.min(100, score * 100))}%` }} />
              )}
            </div>
            <strong>{t(strategyLabel(run.strategy))}</strong>
            <small>{run.gate_score.successes}/{run.gate_score.task_count} {t("Gate tasks")}</small>
          </div>
        );
      })}
    </div>
  );
}

export type ScoreSeries = { id: string; label: string; generations: Generation[] };
type GenerationChartProps = { series: ScoreSeries[] };

export function GenerationChart({ series }: GenerationChartProps) {
  const { t } = useI18n();
  const points = series.flatMap(({ id, generations }) =>
    generations.flatMap((generation) =>
      generation.candidates.flatMap((candidate) => {
        const score = candidate.gate_score.score;
        return score === null ? [] : [{
          runId: id,
          generation: generation.generation,
          candidateId: candidate.candidate_id,
          score,
        }];
      }),
    ),
  );
  const maxGeneration = Math.max(1, ...points.map((point) => point.generation));
  const width = 680;
  const height = 250;
  const left = 46;
  const right = 18;
  const top = 20;
  const bottom = 38;
  const chartWidth = width - left - right;
  const chartHeight = height - top - bottom;
  const palette = ["#3f70df", "#139b84", "#c47c37", "#8c63c8"];

  return (
    <div className="line-chart-wrap">
      {points.length === 0 ? (
        <div className="chart-empty">{t("No certified Gate scores are available for this selection.")}</div>
      ) : (
        <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={t("Persisted candidate Gate scores by generation")}>
          {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
            const y = top + chartHeight * (1 - tick);
            return (
              <g key={tick}>
                <line x1={left} x2={width - right} y1={y} y2={y} className="chart-grid" />
                <text x={left - 10} y={y + 4} textAnchor="end" className="chart-axis-label">{Math.round(tick * 100)}%</text>
              </g>
            );
          })}
          {Array.from({ length: maxGeneration + 1 }, (_, generation) => {
            const x = left + (generation / maxGeneration) * chartWidth;
            return (
              <g key={generation}>
                <line x1={x} x2={x} y1={top} y2={height - bottom} className="chart-grid chart-grid-vertical" />
                <text x={x} y={height - 12} textAnchor="middle" className="chart-axis-label">{t("Gen {{generation}}", { generation })}</text>
              </g>
            );
          })}
          {series.map((item, seriesIndex) => {
            const runPoints = points
              .filter((point) => point.runId === item.id)
              .sort((a, b) => a.generation - b.generation || a.candidateId.localeCompare(b.candidateId));
            const coordinates = runPoints.map((point, pointIndex) => {
              const x = left + (point.generation / maxGeneration) * chartWidth + (pointIndex % 3) * 3;
              const y = top + (1 - point.score) * chartHeight;
              return `${x},${y}`;
            });
            return coordinates.length > 1 ? (
              <polyline key={item.id} points={coordinates.join(" ")} fill="none" stroke={palette[seriesIndex % palette.length]} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
            ) : null;
          })}
          {points.map((point, index) => {
            const seriesIndex = series.findIndex((item) => item.id === point.runId);
            const x = left + (point.generation / maxGeneration) * chartWidth + (index % 2) * 3;
            const y = top + (1 - point.score) * chartHeight;
            const label = series[seriesIndex]?.label ?? point.runId;
            return (
              <circle key={`${point.runId}-${point.candidateId}`} cx={x} cy={y} r="4.5" fill={palette[seriesIndex % palette.length]}>
                <title>{t("{{label}} · generation {{generation}} · {{score}}", { label, generation: point.generation, score: formatPercent(point.score) })}</title>
              </circle>
            );
          })}
        </svg>
      )}
      <div className="chart-legend">
        {series.map((item, index) => <span key={item.id}><i style={{ backgroundColor: palette[index % palette.length] }} />{item.label}</span>)}
      </div>
      <small className="chart-note">{t("Each point is a persisted certified Gate score; unmeasured candidates are omitted.")}</small>
    </div>
  );
}

export function MiniGenerationChart({ generations }: { generations: Generation[] }) {
  const { t } = useI18n();
  return <GenerationChart series={[{ id: "detail", label: t("Gate score"), generations }]} />;
}

export function strategyName(strategy: string): string {
  return strategyLabel(strategy);
}
