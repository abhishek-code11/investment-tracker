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
 *
 * Two clicks measure a stretch of it. The first pins a start; from then on the
 * figures read the *change* from that point and keep reading it as the pointer
 * moves, so the comparison is live before it is committed. The second click
 * freezes what it reads, a third clears. Either side of the start works - the
 * change is always taken from the earlier date to the later one, so clicking
 * leftwards never reports the move backwards.
 */
export function TrendChart({ points, height = 150, mode = 'value' }) {
  const [cursor, setCursor] = useState(null);
  const [anchor, setAnchor] = useState(null);
  const [locked, setLocked] = useState(false);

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

  // Gridlines and the figures to read them by: a line with no scale beside it
  // asks the eye to guess. Deduped, so a flat series draws one rule rather than
  // three stacked on the same pixel.
  const ticks = [...new Set([max, (max + min) / 2, min])];
  // The wash closes on zero rather than on the floor of the box, so a gain that
  // has gone negative shades down *to* zero instead of past it.
  const baseline = yOf(0).toFixed(2);

  // Both held indices are clamped on the way out rather than reset on the way
  // in: the range chips hand this a shorter series while a cursor is still
  // sitting in the old one.
  const last = rows.length - 1;
  const clamp = (next) => Math.max(0, Math.min(last, next));
  const index = cursor === null ? last : clamp(cursor);
  const start = anchor === null ? null : clamp(anchor);
  const active = rows[index];

  const from = start === null ? null : rows[Math.min(start, index)];
  const to = start === null ? null : rows[Math.max(start, index)];
  const comparing = from !== null && from !== to;

  const indexAt = (event) => {
    // Read the box rather than the viewBox: the chart is stretched to fit, so
    // SVG units and screen pixels do not line up.
    const box = event.currentTarget.getBoundingClientRect();
    if (!box.width) return null;
    return clamp(Math.round(((event.clientX - box.left) / box.width) * last));
  };

  /** One click cycles: pin the start, freeze the reading, clear it. */
  const cycle = (next) => {
    setCursor(next);
    if (locked) {
      setAnchor(null);
      setLocked(false);
    } else if (start === null) {
      setAnchor(next);
    } else if (next === start) {
      setAnchor(null); // clicked the start again - never mind
    } else {
      setLocked(true);
    }
  };

  const onPointerMove = (event) => {
    if (locked) return; // frozen until the next click
    const next = indexAt(event);
    if (next !== null) setCursor(next);
  };

  const onPointerDown = (event) => {
    const next = indexAt(event);
    if (next !== null) cycle(next);
  };

  const leave = () => {
    // A measurement in progress survives the pointer leaving; a plain read-out
    // goes back to the latest month, as it always did.
    if (anchor === null) setCursor(null);
  };

  const onKeyDown = (event) => {
    if (event.key === 'Escape') {
      setAnchor(null);
      setLocked(false);
      setCursor(null);
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      cycle(index);
      return;
    }
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: -rows.length, End: rows.length }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    setLocked(false); // moving the cursor is measuring again
    setCursor(clamp(index + step));
  };

  const changeOf = (key) => {
    const delta = to[key] - from[key];
    const base = Math.abs(from[key]);
    return { delta, pct: base ? (delta / base) * 100 : null };
  };

  /** A change carries its sign, so it never needs the colour to be read. */
  const signed = (amount) => `${amount > 0 ? '+' : ''}${currencyCompact(amount)}`;

  const readout = comparing
    ? series.map((line) => `${line.label} ${signed(changeOf(line.key).delta)}`).join(', ')
    : series.map((line) => `${line.label} ${currencyCompact(active[line.key])}`).join(', ');

  const hint = () => {
    if (locked) return 'Click to clear';
    if (comparing) return 'Click to lock · Esc to clear';
    if (start !== null) return 'Move to compare · Esc to clear';
    if (cursor === null) return `${formatDate(rows[0].date)} – ${formatDate(rows[last].date)}`;
    return 'Click to compare';
  };

  const caption = comparing
    ? `Comparing ${formatDate(from.date)} to ${formatDate(to.date)}. ${readout}. ${
        locked ? 'Frozen; press Escape to clear.' : 'Press Enter to freeze it.'
      }`
    : `Portfolio ${mode === 'gain' ? 'gain' : 'value'} from ${formatDate(rows[0].date)} to ${formatDate(
        rows[last].date,
      )}. ${formatDate(active.date)}: ${readout}. Use the arrow keys to read other months, Enter to compare two.`;

  return (
    <figure style={{ margin: 0 }}>
      <div className="chart-row">
        {/* The scale sits in its own gutter rather than over the plot, where it
            would land on the line it is meant to explain. */}
        <div className="chart-gutter" style={{ height }} aria-hidden="true">
          {ticks.map((tick) => (
            <span className="chart-tick" key={tick} style={{ top: (yOf(tick) / 42) * height }}>
              {currencyCompact(tick)}
            </span>
          ))}
        </div>
        <svg
          viewBox="0 0 100 42"
          preserveAspectRatio="none"
          style={{ flex: 1, minWidth: 0, height, display: 'block', touchAction: 'pan-y' }}
          role="img"
          tabIndex={0}
          aria-label={caption}
          onPointerMove={onPointerMove}
          onPointerDown={onPointerDown}
          onPointerLeave={leave}
          onKeyDown={onKeyDown}
          onBlur={leave}
        >
          <defs>
            <linearGradient id="trend-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.22" />
              <stop offset="55%" stopColor="var(--accent)" stopOpacity="0.07" />
              <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
            </linearGradient>
          </defs>

          {ticks.map((tick) => (
            <line
              key={tick}
              x1="0"
              y1={yOf(tick)}
              x2="100"
              y2={yOf(tick)}
              stroke="var(--border)"
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
          ))}

          {comparing && (
            <rect
              x={Math.min(xOf(start), xOf(index))}
              y="0"
              width={Math.abs(xOf(index) - xOf(start))}
              height="42"
              fill="var(--accent)"
              opacity="0.09"
            />
          )}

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
              {line.fill && (
                <path
                  d={`${pathOf(line.key)} L100,${baseline} L0,${baseline} Z`}
                  fill="url(#trend-fill)"
                />
              )}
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

          {comparing && (
            <>
              <line
                x1={xOf(start)}
                y1="0"
                x2={xOf(start)}
                y2="42"
                stroke="var(--accent)"
                strokeWidth="1"
                strokeDasharray="2 2"
                vectorEffect="non-scaling-stroke"
              />
              {series.map((line) => (
                <line
                  key={line.key}
                  x1={xOf(start)}
                  y1={yOf(rows[start][line.key])}
                  x2={xOf(start)}
                  y2={yOf(rows[start][line.key])}
                  stroke={line.color}
                  strokeWidth="4"
                  strokeLinecap="round"
                  opacity="0.75"
                  vectorEffect="non-scaling-stroke"
                />
              ))}
            </>
          )}

          <line
            x1={xOf(index)}
            y1="0"
            x2={xOf(index)}
            y2="42"
            stroke="var(--border-strong)"
            strokeWidth="1"
            opacity="0.5"
            vectorEffect="non-scaling-stroke"
          />
          {series.map((line) => (
            // Zero-length round-capped strokes: a circle would be stretched into
            // an ellipse by preserveAspectRatio="none", these stay dots. The wide
            // faint one is a halo, so the point still reads where the line runs
            // through a gridline or the shaded band.
            <g key={line.key}>
              <line
                x1={xOf(index)}
                y1={yOf(active[line.key])}
                x2={xOf(index)}
                y2={yOf(active[line.key])}
                stroke={line.color}
                strokeWidth="10"
                strokeLinecap="round"
                opacity="0.2"
                vectorEffect="non-scaling-stroke"
              />
              <line
                x1={xOf(index)}
                y1={yOf(active[line.key])}
                x2={xOf(index)}
                y2={yOf(active[line.key])}
                stroke={line.color}
                strokeWidth="5"
                strokeLinecap="round"
                vectorEffect="non-scaling-stroke"
              />
            </g>
          ))}
        </svg>
      </div>

      <figcaption style={{ marginTop: 8, fontSize: 12.5 }}>
        <div className="row" style={{ gap: 14, flexWrap: 'wrap', alignItems: 'baseline' }}>
          <strong>
            {comparing ? `${formatDate(from.date)} → ${formatDate(to.date)}` : formatDate(active.date)}
          </strong>
          {series.map((line) => {
            const change = comparing ? changeOf(line.key) : null;
            return (
              <span className="legend-item" key={line.key}>
                <span className="legend-dot" style={{ background: line.color }} />
                {line.label}{' '}
                {change ? (
                  <>
                    <span className={`num tone-${toneOf(change.delta)}`}>{signed(change.delta)}</span>
                    {change.pct !== null && <span className="faint"> {percent(change.pct)}</span>}
                  </>
                ) : (
                  <span className="num">{currencyCompact(active[line.key])}</span>
                )}
              </span>
            );
          })}
          {mode === 'value' && (
            <span className="faint">
              Gain{' '}
              <span className={`num tone-${toneOf(comparing ? changeOf('gain').delta : active.gain)}`}>
                {comparing ? signed(changeOf('gain').delta) : currencyCompact(active.gain)}
              </span>
            </span>
          )}
          <span className="faint" style={{ marginLeft: 'auto' }}>
            {hint()}
          </span>
        </div>
      </figcaption>
    </figure>
  );
}
