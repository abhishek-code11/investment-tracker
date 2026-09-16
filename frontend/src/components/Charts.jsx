import { useId, useState } from 'react';
import { currencyCompact, formatDate, formatMonth, percent, toNumber, toneOf } from '../utils/format';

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
 *
 * Three things this chart will not do:
 *
 * - **Pretend a guess is a price.** A holding with no valuation recorded on or
 *   before a month end is carried at cost there, and the server says how much
 *   of each point that accounts for. Where a point is *entirely* cost, the line
 *   is drawn dashed and the caption says so, because the alternative is a flat
 *   stretch followed by a jump on the day the first price was marked - which
 *   reads as a sudden gain that never happened.
 * - **Space points evenly.** The last point is today while the rest are month
 *   ends, so the final segment is a few days drawn beside segments of a month.
 *   `xOf` scales by date, and the axis labels underneath line up with it.
 * - **Pin the axis to zero.** A portfolio worth lakhs measured from zero is a
 *   flat line in the top tenth of the plot, and the movement is the whole point
 *   of drawing it. The gain view keeps zero, where the sign is what matters.
 */
export function TrendChart({ points, height = 150, mode = 'value' }) {
  const [cursor, setCursor] = useState(null);
  const [anchor, setAnchor] = useState(null);
  const [locked, setLocked] = useState(false);
  const uid = useId().replace(/:/g, '');

  if (!points || points.length < 2) {
    return <p className="faint">Not enough history yet — this fills in as months pass.</p>;
  }

  const rows = points.map((point) => {
    const invested = toNumber(point.invested);
    const value = toNumber(point.current_value);
    const estimated = toNumber(point.estimated);
    return {
      date: point.date,
      invested,
      current_value: value,
      // The same gain the headline shows: what is still on the table, plus what
      // has already been booked.
      gain: value - invested + toNumber(point.realized_gain),
      // How much of the value is a stand-in, and whether *all* of it is - the
      // partial case is the common one and needs the number, not just the flag.
      estimated,
      guessed: value > 0 && estimated >= value,
    };
  });

  const series = TREND_MODES[mode] || TREND_MODES.value;
  const last = rows.length - 1;
  const drawn = rows.flatMap((row) => series.map((line) => row[line.key]));

  // Fit the axis to the data, except in the gain view where zero is the thing
  // being measured against and has to stay on the chart.
  const low = Math.min(...drawn);
  const high = Math.max(...drawn);
  const pad = (high - low) * 0.06 || Math.abs(high) * 0.06 || 1;
  const min = mode === 'value' ? low - pad : Math.min(low, 0);
  const max = high + pad;
  const span = max - min || 1;

  // Dates, not positions: an ISO date parses to the same instant for every
  // point, so the differences are what matter and the timezone does not.
  const at = (index) => Date.parse(rows[index].date);
  const t0 = at(0);
  const tSpan = at(last) - t0 || 1;
  const xOf = (index) => ((at(index) - t0) / tSpan) * 100;
  const yOf = (amount) => 40 - ((amount - min) / span) * 38;

  const pathOf = (key, from = 0, to = last) =>
    rows
      .slice(from, to + 1)
      .map(
        (row, offset) =>
          `${offset ? 'L' : 'M'}${xOf(from + offset).toFixed(2)},${yOf(row[key]).toFixed(2)}`,
      )
      .join(' ');

  // How many points from the start are pure cost. Drawn dashed, and the first
  // priced point is the date the caption names.
  let guessedRun = 0;
  while (guessedRun < rows.length && rows[guessedRun].guessed) guessedRun += 1;
  const allGuessed = guessedRun === rows.length;

  // The common case is not a wholly unpriced month but a *partly* unpriced one:
  // a few holdings with no price yet, carried at cost inside an otherwise real
  // total. Nothing about the line shows that, so the worst share gets said out
  // loud - and the point where it reaches zero is where the figures become
  // trustworthy, which is also where an apparent step may just be the switch
  // from cost to a real price.
  const guessedShare = Math.max(
    ...rows.map((row) => (row.current_value > 0 ? row.estimated / row.current_value : 0)),
  );
  const firstPriced = rows.findIndex((row) => row.estimated <= 0);

  // The filled series and what it is measured against: the invested line in the
  // value view, the zero line in the gain view. Clipping the band to either
  // side of that reference is what lets a crossing colour itself correctly
  // without working out where it crosses.
  const filled = series.find((line) => line.fill);
  const zeroY = yOf(0).toFixed(2);
  const reference =
    mode === 'value'
      ? rows
          .map((row, index) => ({ index, row }))
          .reverse()
          .map(({ index, row }) => `L${xOf(index).toFixed(2)},${yOf(row.invested).toFixed(2)}`)
          .join(' ')
      : `L100,${zeroY} L0,${zeroY}`;
  const band = `${pathOf(filled.key)} ${reference} Z`;
  const refLine = mode === 'value' ? pathOf('invested') : `M0,${zeroY} L100,${zeroY}`;
  const above = `${refLine} L100,0 L0,0 Z`;
  const below = `${refLine} L100,42 L0,42 Z`;

  // Both held indices are clamped on the way out rather than reset on the way
  // in: the range chips hand this a shorter series while a cursor is still
  // sitting in the old one.
  const clamp = (next) => Math.max(0, Math.min(last, next));
  const index = cursor === null ? last : clamp(cursor);
  const start = anchor === null ? null : clamp(anchor);
  const active = rows[index];

  const from = start === null ? null : rows[Math.min(start, index)];
  const to = start === null ? null : rows[Math.max(start, index)];
  const comparing = from !== null && from !== to;

  const indexAt = (event) => {
    // Read the box rather than the viewBox: the chart is stretched to fit, so
    // SVG units and screen pixels do not line up. Nearest point wins, because
    // the points are no longer evenly spaced.
    const box = event.currentTarget.getBoundingClientRect();
    if (!box.width) return null;
    const pct = ((event.clientX - box.left) / box.width) * 100;
    let best = 0;
    let closest = Infinity;
    rows.forEach((_row, position) => {
      const distance = Math.abs(xOf(position) - pct);
      if (distance < closest) {
        closest = distance;
        best = position;
      }
    });
    return best;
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

  // Three is as many as fits at 360px without the labels colliding.
  const xTicks = [...new Set([0, Math.round(last / 2), last])];

  return (
    <figure style={{ margin: 0 }}>
      <div className="chart-row">
        {/* The scale sits in its own gutter rather than over the plot, where it
            would land on the line it is meant to explain. */}
        <div className="chart-gutter" style={{ height }} aria-hidden="true">
          {[...new Set([max, (max + min) / 2, min])].map((tick) => (
            <span className="chart-tick" key={tick} style={{ top: (yOf(tick) / 42) * height }}>
              {currencyCompact(tick)}
            </span>
          ))}
        </div>

        <div className="chart-plot">
          <svg
            viewBox="0 0 100 42"
            preserveAspectRatio="none"
            style={{ width: '100%', height, display: 'block', touchAction: 'pan-y' }}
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
              <clipPath id={`above-${uid}`}>
                <path d={above} />
              </clipPath>
              <clipPath id={`below-${uid}`}>
                <path d={below} />
              </clipPath>
            </defs>

            {[...new Set([max, (max + min) / 2, min])].map((tick) => (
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

            {/* The gap between the two lines *is* the unrealised gain, so it is
                shaded rather than the space under one line, which means nothing.
                Clipped to each side of the reference so a crossing is coloured
                correctly without anyone working out where it crosses. */}
            {!allGuessed && (
              <>
                <path d={band} fill="var(--positive)" opacity="0.15" clipPath={`url(#above-${uid})`} />
                <path d={band} fill="var(--negative)" opacity="0.15" clipPath={`url(#below-${uid})`} />
              </>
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

            {series.map((line) => {
              // A run of cost-valued months is drawn dashed from the start up
              // to and including the first real price, so the join itself is
              // marked as the guess it partly is.
              const dashedTo = line.fill && guessedRun > 0 ? Math.min(guessedRun, last) : 0;
              return (
                <g key={line.key}>
                  {dashedTo > 0 && (
                    <path
                      d={pathOf(line.key, 0, dashedTo)}
                      fill="none"
                      stroke={line.color}
                      strokeWidth="1.8"
                      strokeDasharray="3 3"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      opacity="0.75"
                      vectorEffect="non-scaling-stroke"
                    />
                  )}
                  <path
                    d={pathOf(line.key, dashedTo, last)}
                    fill="none"
                    stroke={line.color}
                    strokeWidth={line.dashed ? 1.2 : 1.8}
                    strokeDasharray={line.dashed ? '2 2' : undefined}
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    vectorEffect="non-scaling-stroke"
                  />
                </g>
              );
            })}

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
              // Zero-length round-capped strokes: a circle would be stretched
              // into an ellipse by preserveAspectRatio="none", these stay dots.
              // The wide faint one is a halo, so the point still reads where the
              // line runs through a gridline or the shaded band.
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

          <div className="chart-xaxis" aria-hidden="true">
            {xTicks.map((tick) => (
              <span
                key={tick}
                className="chart-tick-x"
                style={{
                  left: `${xOf(tick)}%`,
                  transform: tick === 0 ? 'none' : tick === last ? 'translateX(-100%)' : 'translateX(-50%)',
                }}
              >
                {formatMonth(rows[tick].date)}
              </span>
            ))}
          </div>
        </div>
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

        {(guessedRun > 0 || guessedShare > 0.01) && (
          <p className="faint" style={{ marginTop: 6 }}>
            {allGuessed
              ? 'No price has been recorded yet, so this is what you paid, not what it is worth.'
              : guessedRun > 0
                ? `Dashed until ${formatDate(rows[guessedRun].date)} — no price was recorded `
                  + 'before then, so those months are carried at cost.'
                : `Up to ${Math.round(guessedShare * 100)}% of the value was carried at cost`
                  + `${firstPriced > 0 ? ` before ${formatDate(rows[firstPriced].date)}` : ''}`
                  + ' — some holdings had no price recorded then, so a step there may be the'
                  + ' price arriving rather than the market moving.'}
          </p>
        )}
      </figcaption>
    </figure>
  );
}
