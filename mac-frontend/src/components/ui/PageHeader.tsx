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
      className={`flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-4 ${className}`}
    >
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="truncate text-[22px] font-semibold tracking-[-0.02em] text-[var(--text)]">
            {title}
          </h1>
          {badge}
        </div>
        {meta && (
          <div className="mt-0.5 text-[13px] text-[var(--text-muted)]">
            {meta}
          </div>
        )}
      </div>
      {actions && (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {actions}
        </div>
      )}
    </header>
  );
}
