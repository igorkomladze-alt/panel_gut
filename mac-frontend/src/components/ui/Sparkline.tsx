import { useId } from "react";

export interface SparklineProps {
  values: number[];
  width?: number;
  height?: number;
  stroke?: string;
  fill?: string;
  min?: number;
  max?: number;
  showDot?: boolean;
  className?: string;
}

/**
 * Lightweight smooth SVG sparkline with gradient area fill for real-time SSE telemetry.
 */
export function Sparkline({
  values,
  width = 120,
  height = 28,
  stroke = "var(--accent)",
  fill = "var(--accent)",
  min,
  max,
  showDot = true,
  className = "",
}: SparklineProps) {
  const gradId = useId();
  const data = values.length >= 2 ? values : values.length === 1 ? [values[0], values[0]] : [0, 0];

  const padX = 2;
  const padY = 3;
  const innerW = Math.max(1, width - padX * 2);
  const innerH = Math.max(1, height - padY * 2);

  const dataMin = min ?? Math.min(...data);
  const dataMax = max ?? Math.max(...data);
  const span = Math.max(1e-3, dataMax - dataMin);

  const pts = data.map((v, i) => {
    const x = padX + (i / (data.length - 1)) * innerW;
    const norm = Math.min(1, Math.max(0, (v - dataMin) / span));
    const y = padY + (1 - norm) * innerH;
    return [x, y] as const;
  });

  // Smooth cubic curve through midpoints
  let linePath = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1];
    const [x1, y1] = pts[i];
    const cx = ((x0 + x1) / 2).toFixed(1);
    linePath += ` C ${cx} ${y0.toFixed(1)}, ${cx} ${y1.toFixed(1)}, ${x1.toFixed(1)} ${y1.toFixed(1)}`;
  }

  const last = pts[pts.length - 1];
  const areaPath = `${linePath} L ${last[0].toFixed(1)} ${height} L ${pts[0][0].toFixed(1)} ${height} Z`;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={height}
      aria-hidden="true"
      className={`overflow-visible ${className}`}
    >
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={fill} stopOpacity="0.28" />
          <stop offset="100%" stopColor={fill} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={areaPath} fill={`url(#${gradId})`} />
      <path
        d={linePath}
        fill="none"
        stroke={stroke}
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {showDot && (
        <circle
          cx={last[0]}
          cy={last[1]}
          r="2.2"
          fill={stroke}
        />
      )}
    </svg>
  );
}
