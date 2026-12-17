import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "accent" | "ok" | "warn" | "err";

export interface BadgeProps {
  tone?: BadgeTone;
  dot?: boolean;
  pulse?: boolean;
  className?: string;
  children: ReactNode;
}

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral:
    "bg-[var(--surface-2)] text-[var(--text-secondary)] border-[var(--border)]",
  accent:
    "bg-[var(--accent-soft)] text-[var(--accent)] border-[var(--accent-border)]",
  ok: "bg-[var(--ok-soft)] text-[var(--ok)] border-[var(--ok-border)]",
  warn: "bg-[var(--warn-soft)] text-[var(--warn)] border-[var(--warn-border)]",
  err: "bg-[var(--err-soft)] text-[var(--err)] border-[var(--err-border)]",
};

const DOT_CLASSES: Record<BadgeTone, string> = {
  neutral: "bg-[var(--text-muted)]",
  accent: "bg-[var(--accent)]",
  ok: "bg-[var(--ok)]",
  warn: "bg-[var(--warn)]",
  err: "bg-[var(--err)]",
};

export function Badge({
  tone = "neutral",
  dot = false,
  pulse = false,
  className = "",
  children,
}: BadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium leading-5 ${TONE_CLASSES[tone]} ${className}`}
    >
      {dot && (
        <span
          className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT_CLASSES[tone]} ${pulse ? "animate-pulse" : ""}`}
        />
      )}
      {children}
    </span>
  );
}
