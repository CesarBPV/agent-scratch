// Gráficos SVG sin dependencias. Reglas (skill dataviz): una sola escala Y, líneas de 2px, columnas <= 24px con punta
// redondeada de 4px apoyadas en la base, rejilla recesiva, texto con tinta de texto (nunca el color de la serie),
// leyenda si hay 2+ series, tooltip al pasar el mouse o con el foco, y una vista de tabla siempre disponible.
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

export interface Series {
  key: string;
  label: string;
  color: string; // var(--series-n): el color sigue a la serie, nunca a su posición
}

type Row = Record<string, number | string | null>;

const HEIGHT = 200;
const PAD = { top: 16, right: 56, bottom: 26, left: 44 };

/** Máximo del eje con 4 pasos limpios (0 / 10K / 20K / 30K / 40K): el paso se redondea, no el máximo. */
function niceMax(value: number): number {
  if (value <= 0) return 4;
  const raw = value / 4;
  const exponent = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 2.5, 5, 10].find((candidate) => candidate * exponent >= raw) ?? 10) * exponent;
  return step * 4;
}

function ticks(max: number): number[] {
  return [0, 0.25, 0.5, 0.75, 1].map((fraction) => fraction * max);
}

/** Etiquetas del eje X cada `every`, sin pisar la última. */
function showX(index: number, last: number, every: number): boolean {
  return index === last || (index % every === 0 && last - index >= every * 0.75);
}

function tickLabel(value: number, format: (value: number) => string): string {
  return format(value);
}

function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(560);
  useLayoutEffect(() => {
    if (!ref.current || typeof ResizeObserver === "undefined") return;
    setWidth(Math.max(240, ref.current.clientWidth));
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, entry.contentRect.width)));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

interface ChartShellProps {
  title: string;
  subtitle?: string;
  series: Series[];
  rows: Row[];
  xKey: string;
  xLabel: (value: string) => string;
  format: (value: number) => string;
  legendKind: "line" | "rect";
  children: (width: number) => ReactNode;
}

function ChartShell({ title, subtitle, series, rows, xKey, xLabel, format, legendKind, children }: ChartShellProps) {
  const [showTable, setShowTable] = useState(false);
  const [ref, width] = useWidth();
  return (
    <div className="chart-card">
      <div className="chart-top">
        <div>
          <h3>{title}</h3>
          {subtitle && <div className="c-sub">{subtitle}</div>}
        </div>
        <button className="toggle-table" onClick={() => setShowTable((value) => !value)}>
          {showTable ? "Ver gráfico" : "Ver tabla"}
        </button>
      </div>
      {series.length > 1 && !showTable && (
        <div className="legend">
          {series.map((item) => (
            <span key={item.key}>
              <i className={legendKind === "line" ? "key-line" : "key-rect"} style={{ background: item.color }} />
              {item.label}
            </span>
          ))}
        </div>
      )}
      <div ref={ref}>
        {showTable ? (
          <div className="table-wrap" style={{ maxHeight: 260 }}>
            <table className="data">
              <thead>
                <tr>
                  <th>Fecha</th>
                  {series.map((item) => (
                    <th key={item.key} className="right">{item.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={String(row[xKey])}>
                    <td>{xLabel(String(row[xKey]))}</td>
                    {series.map((item) => (
                      <td key={item.key} className="right num">{row[item.key] == null ? "—" : format(Number(row[item.key]))}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : rows.length === 0 ? (
          <div className="chart-empty">Sin datos todavía</div>
        ) : (
          children(width)
        )}
      </div>
    </div>
  );
}

interface TimeChartProps {
  title: string;
  subtitle?: string;
  rows: Row[];
  xKey: string;
  series: Series[];
  format?: (value: number) => string;
  xLabel?: (value: string) => string;
  maxValue?: number; // p. ej. 1 para tasas
}

/** Series en el tiempo: líneas de 2px, la primera con un velo de área al 10 %, crosshair que busca la X más cercana. */
export function TimeChart({ title, subtitle, rows, xKey, series, format = String, xLabel = String, maxValue }: TimeChartProps) {
  const [hover, setHover] = useState<number | null>(null);
  return (
    <ChartShell title={title} subtitle={subtitle} series={series} rows={rows} xKey={xKey} xLabel={xLabel} format={format} legendKind="line">
      {(width) => {
        const innerW = width - PAD.left - PAD.right;
        const innerH = HEIGHT - PAD.top - PAD.bottom;
        const values = rows.flatMap((row) => series.map((item) => Number(row[item.key] ?? 0)));
        const max = maxValue ?? niceMax(Math.max(...values, 0));
        const x = (index: number) => PAD.left + (rows.length === 1 ? innerW / 2 : (index / (rows.length - 1)) * innerW);
        const y = (value: number) => PAD.top + innerH - (value / max) * innerH;
        const path = (key: string) =>
          rows
            .map((row, index) => (row[key] == null ? null : `${x(index)},${y(Number(row[key]))}`))
            .filter(Boolean)
            .map((point, index) => `${index === 0 ? "M" : "L"}${point}`)
            .join(" ");
        const labelEvery = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor(innerW / 70))));
        const last = rows.length - 1;
        const onMove = (event: React.PointerEvent<SVGRectElement>) => {
          const box = event.currentTarget.getBoundingClientRect();
          const relative = ((event.clientX - box.left) / box.width) * innerW;
          setHover(Math.max(0, Math.min(last, Math.round((relative / innerW) * last))));
        };
        const endLabels = series
          .map((item) => ({ item, value: rows[last][item.key] }))
          .filter((entry) => entry.value != null)
          .map((entry) => ({ ...entry, y: y(Number(entry.value)) }));
        const collide = endLabels.length === 2 && Math.abs(endLabels[0].y - endLabels[1].y) < 14;
        return (
          <div style={{ position: "relative" }}>
            <svg className="chart-svg" width={width} height={HEIGHT} role="img" aria-label={title}>
              {ticks(max).map((tick) => (
                <g key={tick}>
                  <line x1={PAD.left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} stroke={tick === 0 ? "var(--chart-axis)" : "var(--chart-grid)"} strokeWidth={1} />
                  <text x={PAD.left - 8} y={y(tick) + 4} textAnchor="end">{tickLabel(tick, format)}</text>
                </g>
              ))}
              {rows.map((row, index) =>
                showX(index, last, labelEvery) ? (
                  <text key={index} x={x(index)} y={HEIGHT - 6} textAnchor="middle">{xLabel(String(row[xKey]))}</text>
                ) : null,
              )}
              {series[0] && rows.length > 1 && (
                <path d={`${path(series[0].key)} L${x(last)},${y(0)} L${x(0)},${y(0)} Z`} fill={series[0].color} opacity={0.1} />
              )}
              {series.map((item) => (
                <path key={item.key} d={path(item.key)} fill="none" stroke={item.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              ))}
              {hover != null && <line x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={PAD.top + innerH} stroke="var(--chart-axis)" strokeWidth={1} />}
              {series.map((item) => {
                const index = hover ?? last;
                const value = rows[index][item.key];
                return value == null ? null : (
                  <circle key={item.key} cx={x(index)} cy={y(Number(value))} r={4} fill={item.color} stroke="var(--chart-surface)" strokeWidth={2} />
                );
              })}
              {/* etiqueta directa al final de cada serie; si chocan, la leyenda y el tooltip las cubren */}
              {!collide &&
                endLabels.map(({ item, value, y: labelY }) => (
                  <text key={item.key} className="end-label" x={x(last) + 8} y={labelY + 4}>{format(Number(value))}</text>
                ))}
              <rect
                x={PAD.left}
                y={PAD.top}
                width={innerW}
                height={innerH}
                fill="transparent"
                tabIndex={0}
                aria-label="Explorar valores"
                onPointerMove={onMove}
                onPointerLeave={() => setHover(null)}
                onFocus={() => setHover(last)}
                onBlur={() => setHover(null)}
                onKeyDown={(event) => {
                  if (event.key === "ArrowLeft") setHover((value) => Math.max(0, (value ?? last) - 1));
                  if (event.key === "ArrowRight") setHover((value) => Math.min(last, (value ?? 0) + 1));
                }}
              />
            </svg>
            {hover != null && (
              <div className="chart-tooltip" style={{ left: Math.min(x(hover) + 12, width - 150), top: 8 }}>
                <div className="tt-title">{xLabel(String(rows[hover][xKey]))}</div>
                {series.map((item) => (
                  <div className="tt-row" key={item.key}>
                    <i className="tt-key" style={{ background: item.color }} />
                    <strong>{rows[hover][item.key] == null ? "—" : format(Number(rows[hover][item.key]))}</strong>
                    <span className="muted">{item.label}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      }}
    </ChartShell>
  );
}

interface ColumnChartProps {
  title: string;
  subtitle?: string;
  rows: Row[];
  xKey: string;
  series: Series[]; // 1 o 2 series, agrupadas lado a lado con 2px de separación
  format?: (value: number) => string;
  xLabel?: (value: string) => string;
}

/** Columnas por categoría o día: cada columna es su propio objetivo de hover y de foco. */
export function ColumnChart({ title, subtitle, rows, xKey, series, format = String, xLabel = String }: ColumnChartProps) {
  const [hover, setHover] = useState<number | null>(null);
  return (
    <ChartShell title={title} subtitle={subtitle} series={series} rows={rows} xKey={xKey} xLabel={xLabel} format={format} legendKind="rect">
      {(width) => {
        const innerW = width - PAD.left - PAD.right;
        const innerH = HEIGHT - PAD.top - PAD.bottom;
        const values = rows.flatMap((row) => series.map((item) => Number(row[item.key] ?? 0)));
        const max = niceMax(Math.max(...values, 0));
        const band = innerW / rows.length;
        const barW = Math.min(24, (band * 0.7 - 2 * (series.length - 1)) / series.length);
        const groupW = barW * series.length + 2 * (series.length - 1);
        const y = (value: number) => PAD.top + innerH - (value / max) * innerH;
        const labelEvery = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor(innerW / 60))));
        const peak = values.indexOf(Math.max(...values));
        return (
          <div style={{ position: "relative" }}>
            <svg className="chart-svg" width={width} height={HEIGHT} role="img" aria-label={title}>
              {ticks(max).map((tick) => (
                <g key={tick}>
                  <line x1={PAD.left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} stroke={tick === 0 ? "var(--chart-axis)" : "var(--chart-grid)"} strokeWidth={1} />
                  <text x={PAD.left - 8} y={y(tick) + 4} textAnchor="end">{tickLabel(tick, format)}</text>
                </g>
              ))}
              {rows.map((row, index) => {
                const left = PAD.left + band * index + (band - groupW) / 2;
                return (
                  <g key={String(row[xKey])}>
                    {showX(index, rows.length - 1, labelEvery) && (
                      <text x={PAD.left + band * index + band / 2} y={HEIGHT - 6} textAnchor="middle">{xLabel(String(row[xKey]))}</text>
                    )}
                    <rect
                      className="bar-hit"
                      x={PAD.left + band * index}
                      y={PAD.top}
                      width={band}
                      height={innerH}
                      fill={hover === index ? "var(--chart-grid)" : "transparent"}
                      opacity={0.5}
                      tabIndex={0}
                      aria-label={`${xLabel(String(row[xKey]))}: ${series.map((item) => `${item.label} ${format(Number(row[item.key] ?? 0))}`).join(", ")}`}
                      onPointerEnter={() => setHover(index)}
                      onPointerLeave={() => setHover(null)}
                      onFocus={() => setHover(index)}
                      onBlur={() => setHover(null)}
                    />
                    {series.map((item, seriesIndex) => {
                      const value = Number(row[item.key] ?? 0);
                      const top = y(value);
                      const height = PAD.top + innerH - top;
                      const barX = left + seriesIndex * (barW + 2);
                      const r = Math.min(4, height, barW / 2);
                      // punta redondeada de 4px, base recta
                      const d = height <= 0 ? "" : `M${barX},${top + height} L${barX},${top + r} Q${barX},${top} ${barX + r},${top} L${barX + barW - r},${top} Q${barX + barW},${top} ${barX + barW},${top + r} L${barX + barW},${top + height} Z`;
                      const flat = index * series.length + seriesIndex;
                      return (
                        <g key={item.key} pointerEvents="none">
                          {d && <path d={d} fill={item.color} />}
                          {flat === peak && value > 0 && (
                            <text className="end-label" x={barX + barW / 2} y={top - 5} textAnchor="middle">{format(value)}</text>
                          )}
                        </g>
                      );
                    })}
                  </g>
                );
              })}
            </svg>
            {hover != null && (
              <div className="chart-tooltip" style={{ left: Math.min(PAD.left + band * hover + band / 2 + 10, width - 150), top: 8 }}>
                <div className="tt-title">{xLabel(String(rows[hover][xKey]))}</div>
                {series.map((item) => (
                  <div className="tt-row" key={item.key}>
                    <i className="tt-key" style={{ background: item.color, height: 8, width: 8, borderRadius: 2 }} />
                    <strong>{format(Number(rows[hover][item.key] ?? 0))}</strong>
                    <span className="muted">{item.label}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      }}
    </ChartShell>
  );
}

/** Stat tile: etiqueta, valor, nota opcional. Un número no necesita gráfico. */
export function Tile({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="tile">
      <div className="t-label">{label}</div>
      <div className="t-value">{value}</div>
      {note && <div className="t-note">{note}</div>}
    </div>
  );
}
