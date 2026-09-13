import { useState } from 'react';
import { currencyCompact, formatDate, percent, toNumber, toneOf } from '../utils/format';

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

export const TREND_MODES = {
  value: [
    { key: 'current_value', label: 'Value', color: 'var(--accent)', fill: true },
    { key: 'invested', label: 'Invested', color: 'var(--text-faint)', dashed: true },
  ],
  gain: [{ key: 'gain', label: 'Gain', color: 'var(--accent)', fill: true }],
};

/**
 * Portfolio value month by month, with a read-out that moves.
 *
 * A line whose only readable point is its right-hand end answers one question.
 * Pointer or arrow keys move a cursor along the series and the figures below
 * follow it, so any month can be read. `mode` swaps value-against-invested for
 * the gain the two of them imply, which is the same series asked differently.
 */
export function TrendChart({ points, height = 150, mode = 'value' }) {
  const [cursor, setCursor] = useState(null);

  if (!points || points.length < 2) {
    return <p className="faint">Not enough history yet — this fills in as months pass.</p>;
  }

  const rows = points.map((point) => {
    const invested = toNumber(point.invested);
    const value = toNumber(point.current_value);
    return {
      date: point.date,
      invested,
      current_value: value,
      // The same gain the headline shows: what is still on the table, plus what
      // has already been booked.
      gain: value - invested + toNumber(point.realized_gain),
    };
  });

  const series = TREND_MODES[mode] || TREND_MODES.value;
  const drawn = rows.flatMap((row) => series.map((line) => row[line.key]));
  const max = Math.max(...drawn);
  const min = Math.min(...drawn, 0);
  const span = max - min || 1;
  const xOf = (index) => (index / (rows.length - 1)) * 100;
  const yOf = (amount) => 40 - ((amount - min) / span) * 38;
  const pathOf = (key) =>
    rows.map((row, index) => `${index ? 'L' : 'M'}${xOf(index).toFixed(2)},${yOf(row[key]).toFixed(2)}`).join(' ');

  const index = cursor === null ? rows.length - 1 : cursor;
  const active = rows[index];
  const moveTo = (next) => setCursor(Math.max(0, Math.min(rows.length - 1, next)));

  const onPointer = (event) => {
    // Read the box rather than the viewBox: the chart is stretched to fit, so
    // SVG units and screen pixels do not line up.
    const box = event.currentTarget.getBoundingClientRect();
    if (!box.width) return;
    moveTo(Math.round(((event.clientX - box.left) / box.width) * (rows.length - 1)));
  };

  const onKeyDown = (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: -rows.length, End: rows.length }[event.key];
    if (step === undefined) {
      if (event.key === 'Escape') setCursor(null);
      return;
    }
    event.preventDefault();
    moveTo(index + step);
  };

  const label = series
    .map((line) => `${line.label} ${currencyCompact(active[line.key])}`)
    .join(', ');

  return (
    <figure style={{ margin: 0 }}>
      <svg
        viewBox="0 0 100 42"
        preserveAspectRatio="none"
        style={{ width: '100%', height, display: 'block', touchAction: 'pan-y' }}
        role="img"
        tabIndex={0}
        aria-label={`Portfolio ${mode === 'gain' ? 'gain' : 'value'} from ${formatDate(rows[0].date)} to ${formatDate(rows[rows.length - 1].date)}. ${formatDate(active.date)}: ${label}. Use the arrow keys to read other months.`}
        onPointerMove={onPointer}
        onPointerDown={onPointer}
        onPointerLeave={() => setCursor(null)}
        onKeyDown={onKeyDown}
        onBlur={() => setCursor(null)}
      >
        <defs>
          <linearGradient id="trend-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.18" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </linearGradient>
        </defs>

        {min < 0 && (
          <line
            x1="0"
            y1={yOf(0)}
            x2="100"
            y2={yOf(0)}
            stroke="var(--border-strong)"
            strokeWidth="1"
            strokeDasharray="3 3"
            vectorEffect="non-scaling-stroke"
          />
        )}

        {series.map((line) => (
          <g key={line.key}>
            {line.fill && <path d={`${pathOf(line.key)} L100,42 L0,42 Z`} fill="url(#trend-fill)" />}
            <path
              d={pathOf(line.key)}
              fill="none"
              stroke={line.color}
              strokeWidth={line.dashed ? 1.2 : 1.8}
              strokeDasharray={line.dashed ? '2 2' : undefined}
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          </g>
        ))}

        <line
          x1={xOf(index)}
          y1="0"
          x2={xOf(index)}
          y2="42"
          stroke="var(--border-strong)"
          strokeWidth="1"
          vectorEffect="non-scaling-stroke"
        />
        {series.map((line) => (
          // A zero-length round-capped stroke: a circle would be stretched into
          // an ellipse by preserveAspectRatio="none", this stays a dot.
          <line
            key={line.key}
            x1={xOf(index)}
            y1={yOf(active[line.key])}
            x2={xOf(index)}
            y2={yOf(active[line.key])}
            stroke={line.color}
            strokeWidth="5"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </svg>

      <figcaption style={{ marginTop: 8, fontSize: 12.5 }}>
        <div className="row" style={{ gap: 14, flexWrap: 'wrap', alignItems: 'baseline' }}>
          <strong>{formatDate(active.date)}</strong>
          {series.map((line) => (
            <span className="legend-item" key={line.key}>
              <span className="legend-dot" style={{ background: line.color }} />
              {line.label} <span className="num">{currencyCompact(active[line.key])}</span>
            </span>
          ))}
          {mode === 'value' && (
            <span className="faint">
              Gain{' '}
              <span className={`num tone-${toneOf(active.gain)}`}>{currencyCompact(active.gain)}</span>
            </span>
          )}
          <span className="faint" style={{ marginLeft: 'auto' }}>
            {cursor === null
              ? `${formatDate(rows[0].date)} – ${formatDate(rows[rows.length - 1].date)}`
              : `${index + 1} of ${rows.length}`}
          </span>
        </div>
      </figcaption>
    </figure>
  );
}
