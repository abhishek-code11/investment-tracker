import { currencyCompact, formatDate, percent, toNumber } from '../utils/format';

/**
 * Hand-drawn SVG charts. Three shapes do not justify a charting library, and
 * owning the markup is what keeps them legible on a 360px screen.
 *
 * Category hues avoid the semantic green/red so a colour never reads as a gain
 * or a loss by accident.
 */
export const CATEGORY_COLORS = {
  STOCK: 'var(--chart-1)',
  MUTUAL_FUND: 'var(--chart-2)',
  FIXED_DEPOSIT: 'var(--chart-3)',
  GOLD: 'var(--chart-4)',
};

/** Ordered hues for anything without a fixed category (report rows, users). */
export const SERIES_COLORS = [
  'var(--chart-1)',
  'var(--chart-2)',
  'var(--chart-3)',
  'var(--chart-4)',
  'var(--chart-5)',
];

export function Donut({ slices, total, centerLabel, size = 148 }) {
  const positive = slices.filter((slice) => toNumber(slice.value) > 0);
  const sum = positive.reduce((acc, slice) => acc + toNumber(slice.value), 0);

  if (!sum) {
    return (
      <div className="donut-wrap">
        <svg width={size} height={size} viewBox="0 0 120 120" aria-hidden="true" className="donut">
          <circle cx="60" cy="60" r="46" fill="none" stroke="var(--surface-sunken)" strokeWidth="16" />
        </svg>
        <p className="faint">Nothing allocated yet.</p>
      </div>
    );
  }

  const radius = 46;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;

  return (
    <div className="donut-wrap">
      <svg width={size} height={size} viewBox="0 0 120 120" className="donut" role="img"
        aria-label={`Allocation: ${positive.map((s) => `${s.label} ${percent((toNumber(s.value) / sum) * 100)}`).join(', ')}`}>
        <circle cx="60" cy="60" r={radius} fill="none" stroke="var(--surface-sunken)" strokeWidth="16" />
        {positive.map((slice) => {
          const fraction = toNumber(slice.value) / sum;
          const dash = fraction * circumference;
          const element = (
            <circle
              key={slice.key}
              cx="60"
              cy="60"
              r={radius}
              fill="none"
              stroke={slice.color}
              strokeWidth="16"
              strokeDasharray={`${dash} ${circumference - dash}`}
              strokeDashoffset={-offset}
              transform="rotate(-90 60 60)"
            />
          );
          offset += dash;
          return element;
        })}
        {centerLabel && (
          <>
            <text x="60" y="57" textAnchor="middle" fontSize="9" fill="var(--text-muted)">
              {centerLabel}
            </text>
            <text x="60" y="71" textAnchor="middle" fontSize="13" fontWeight="640" fill="var(--text)">
              {currencyCompact(total)}
            </text>
          </>
        )}
      </svg>

      <ul className="legend" style={{ listStyle: 'none', margin: 0, padding: 0, flex: 1, minWidth: 150 }}>
        {positive.map((slice) => (
          <li key={slice.key} className="legend-item">
            <span className="legend-dot" style={{ background: slice.color }} />
            <span className="legend-name">{slice.label}</span>
            <span className="num muted">{percent((toNumber(slice.value) / sum) * 100).replace('+', '')}</span>
            <span className="num" style={{ fontWeight: 560 }}>{currencyCompact(slice.value)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Horizontal bars - reads better than a pie for comparing gain across categories. */
export function BarList({ items }) {
  const max = Math.max(1, ...items.map((item) => Math.abs(toNumber(item.value))));
  return (
    <div className="stack-sm">
      {items.map((item) => {
        const amount = toNumber(item.value);
        const tone = amount < 0 ? 'var(--negative)' : 'var(--positive)';
        return (
          <div key={item.key}>
            <div className="row-between" style={{ fontSize: 13, marginBottom: 4 }}>
              <span className="legend-name">{item.label}</span>
              <span className="num" style={{ color: tone, fontWeight: 560 }}>
                {amount > 0 ? '+' : ''}
                {currencyCompact(amount)}
              </span>
            </div>
            <div className="bar-track">
              <div
                className="bar-fill"
                style={{ width: `${(Math.abs(amount) / max) * 100}%`, background: item.color || tone }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** Portfolio value against money put in, over time. */
export function TrendChart({ points, height = 150 }) {
  if (!points || points.length < 2) {
    return <p className="faint">Not enough history yet — this fills in as months pass.</p>;
  }

  const values = points.flatMap((point) => [toNumber(point.current_value), toNumber(point.invested)]);
  const max = Math.max(...values);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const width = 100;

  const toPath = (key) =>
    points
      .map((point, index) => {
        const x = (index / (points.length - 1)) * width;
        const y = 40 - ((toNumber(point[key]) - min) / span) * 38;
        return `${index === 0 ? 'M' : 'L'}${x.toFixed(2)},${y.toFixed(2)}`;
      })
      .join(' ');

  const valuePath = toPath('current_value');
  const last = points[points.length - 1];

  return (
    <figure style={{ margin: 0 }}>
      <svg
        viewBox="0 0 100 42"
        preserveAspectRatio="none"
        style={{ width: '100%', height, display: 'block' }}
        role="img"
        aria-label={`Portfolio value from ${formatDate(points[0].date)} to ${formatDate(last.date)}, ending at ${currencyCompact(last.current_value)}`}
      >
        <defs>
          <linearGradient id="trend-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.18" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={`${valuePath} L100,42 L0,42 Z`} fill="url(#trend-fill)" />
        <path
          d={toPath('invested')}
          fill="none"
          stroke="var(--text-faint)"
          strokeWidth="1.2"
          strokeDasharray="2 2"
          vectorEffect="non-scaling-stroke"
        />
        <path
          d={valuePath}
          fill="none"
          stroke="var(--accent)"
          strokeWidth="1.8"
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <figcaption className="row" style={{ gap: 16, marginTop: 8, fontSize: 12.5 }}>
        <span className="legend-item">
          <span className="legend-dot" style={{ background: 'var(--accent)' }} />
          Value
        </span>
        <span className="legend-item">
          <span className="legend-dot" style={{ background: 'var(--text-faint)' }} />
          Invested
        </span>
        <span className="faint" style={{ marginLeft: 'auto' }}>
          {formatDate(points[0].date)} – {formatDate(last.date)}
        </span>
      </figcaption>
    </figure>
  );
}
