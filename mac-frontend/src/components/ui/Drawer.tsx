import { type ReactNode } from "react";
import { X } from "lucide-react";
import { Button } from "./Button";
import { useDialogA11y } from "./useDialogA11y";

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  footer?: ReactNode;
  widthClass?: string;
  children: ReactNode;
}

export function Drawer({
  open,
  onClose,
  title,
  description,
  footer,
  widthClass = "max-w-xl",
  children,
}: DrawerProps) {
  const dialogRef = useDialogA11y(open, onClose);

  if (!open) return null;

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex justify-end bg-black/55 backdrop-blur-xs outline-none"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className={`flex h-full w-full ${widthClass} flex-col border-l border-[var(--border-strong)] bg-[var(--surface)] shadow-[var(--shadow-popover)]`}
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border)] px-6 py-4">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold text-[var(--text)]">{title}</h2>
            {description && (
              <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">
                {description}
              </p>
            )}
          </div>
          <Button
            variant="ghost"
            size="icon"
            onClick={onClose}
            aria-label="Закрыть панель"
            className="h-8 w-8 shrink-0"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>

        {footer && (
          <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] bg-[var(--surface-elevated)]/60 px-6 py-4">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}
