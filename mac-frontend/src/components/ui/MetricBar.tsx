import type { ReactNode } from "react";

export interface MetricBarProps {
  value: number | null;
  label?: string;
  icon?: ReactNode;
  showValue?: boolean;
  height?: "sm" | "md";
  className?: string;
}

export function metricTone(percent: number | null): "neutral" | "ok" | "warn" | "err" {
  if (percent === null) return "neutral";
  if (percent >= 85) return "err";
  if (percent >= 65) return "warn";
  return "ok";
}

const BAR_COLOR: Record<"neutral" | "ok" | "warn" | "err", string> = {
  neutral: "bg-[var(--border-strong)]",
  ok: "bg-[var(--accent)]",
  warn: "bg-[var(--warn)]",
  err: "bg-[var(--err)]",
};

export function MetricBar({
  value,
  label,
  icon,
  showValue = false,
  height = "md",
  className = "",
}: MetricBarProps) {
  const pct =
    value !== null && Number.isFinite(value)
      ? Math.min(100, Math.max(0, Math.round(value)))
      : null;
  const tone = metricTone(pct);

  return (
    <div className={`space-y-1.5 ${className}`}>
      {(label || showValue) && (
        <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
          {label && (
            <span className="inline-flex items-center gap-1.5">
              {icon}
              {label}
            </span>
          )}
          {showValue && (
            <span className="font-mono-tabular font-medium text-[var(--text)]">
              {pct !== null ? `${pct}%` : "—"}
            </span>
          )}
        </div>
      )}
      <div
        className={`w-full overflow-hidden rounded-full bg-[var(--surface-elevated)] ${
          height === "sm" ? "h-1.5" : "h-2"
        }`}
      >
        <div
          className={`h-full rounded-full transition-[width] duration-300 ${BAR_COLOR[tone]}`}
          style={{ width: `${pct ?? 0}%` }}
        />
      </div>
    </div>
  );
}
