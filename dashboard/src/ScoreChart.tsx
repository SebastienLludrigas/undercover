/** One version's score on a measure. */
export interface Point {
  version: number;
  value: number;
}

const WIDTH = 560;
const HEIGHT = 240;
const LEFT = 48;
const RIGHT = 24;
const TOP = 16;
const BOTTOM = 32;
const PLOT_WIDTH = WIDTH - LEFT - RIGHT;
const PLOT_HEIGHT = HEIGHT - TOP - BOTTOM;

/** A small line chart of one held-out measure across versions, from 0 to `max`,
 * with the objective's floor dashed. Each point names its version and value on
 * hover, and the latest is labelled. */
export function ScoreChart({
  title,
  points,
  max,
  floor,
  format,
}: Readonly<{
  title: string;
  points: Point[];
  max: number;
  floor: number | null;
  format: (value: number) => string;
}>) {
  const step = points.length > 1 ? PLOT_WIDTH / (points.length - 1) : 0;
  const x = (index: number) =>
    LEFT + (points.length > 1 ? index * step : PLOT_WIDTH / 2);
  const y = (value: number) => TOP + (1 - value / max) * PLOT_HEIGHT;
  const line = points
    .map((point, index) => `${String(x(index))},${String(y(point.value))}`)
    .join(" ");
  const last = points.at(-1);
  return (
    <figure className="score-chart">
      <figcaption>{title}</figcaption>
      <svg
        viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT)}`}
        role="img"
        aria-label={`${title} of each version`}
      >
        {[0, max / 2, max].map((tick) => (
          <g key={tick} className="grid">
            <line x1={LEFT} x2={WIDTH - RIGHT} y1={y(tick)} y2={y(tick)} />
            <text x={LEFT - 8} y={y(tick)} textAnchor="end" dy="0.32em">
              {format(tick)}
            </text>
          </g>
        ))}
        {floor !== null && (
          <g className="floor">
            <line x1={LEFT} x2={WIDTH - RIGHT} y1={y(floor)} y2={y(floor)} />
            <text x={WIDTH - RIGHT} y={y(floor) - 6} textAnchor="end">
              Objective {format(floor)}
            </text>
          </g>
        )}
        <polyline className="series" points={line} />
        {points.map((point, index) => (
          <g key={point.version} className="mark">
            <text
              className="axis"
              x={x(index)}
              y={HEIGHT - 10}
              textAnchor="middle"
            >
              v{point.version}
            </text>
            <circle className="point" cx={x(index)} cy={y(point.value)} r={5} />
            <circle className="hit" cx={x(index)} cy={y(point.value)} r={14}>
              <title>{`Version ${String(point.version)}: ${format(point.value)}`}</title>
            </circle>
          </g>
        ))}
        {last && (
          <text
            className="value"
            x={x(points.length - 1)}
            y={y(last.value) - 12}
            textAnchor="middle"
          >
            {format(last.value)}
          </text>
        )}
      </svg>
    </figure>
  );
}
