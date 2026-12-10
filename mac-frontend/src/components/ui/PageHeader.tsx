import type { ReactNode } from "react";

export interface PageHeaderProps {
  title: string;
  badge?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

export function PageHeader({
  title,
  badge,
  meta,
  actions,
  className = "",
}: PageHeaderProps) {
  return (
    <header
      className={`flex flex-wrap items-start justify-between gap-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] px-5 py-4 shadow-[var(--shadow-card)] ${className}`}
    >
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="truncate text-xl font-semibold tracking-tight text-[var(--text)]">
            {title}
          </h1>
          {badge}
        </div>
        {meta && (
          <div className="font-mono-tabular mt-1.5 text-[13px] text-[var(--text-muted)]">
            {meta}
          </div>
        )}
      </div>
      {actions && (
        <div className="flex w-full max-w-full flex-wrap items-center gap-2">
          {actions}
        </div>
      )}
    </header>
  );
}
