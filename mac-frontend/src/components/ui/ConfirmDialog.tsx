import { AlertTriangle, X } from "lucide-react";
import { Button } from "./Button";
import { Card } from "./Card";
import { useDialogA11y } from "./useDialogA11y";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Подтвердить",
  cancelLabel = "Отмена",
  danger = true,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const dialogRef = useDialogA11y(open, onCancel, { disableEscape: busy });

  if (!open) return null;

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs outline-none"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onCancel();
      }}
    >
      <Card
        elevated
        padding="lg"
        className="w-full max-w-md shadow-[var(--shadow-popover)]"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span
              className={`mt-0.5 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border ${
                danger
                  ? "border-[var(--err-border)] bg-[var(--err-soft)] text-[var(--err)]"
                  : "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]"
              }`}
            >
              <AlertTriangle className="h-4 w-4" />
            </span>
            <div>
              <h3 className="text-base font-semibold text-[var(--text)]">
                {title}
              </h3>
              <p className="mt-1.5 whitespace-pre-line text-sm text-[var(--text-secondary)]">
                {description}
              </p>
            </div>
          </div>
          <Button
            variant="ghost"
            size="icon"
            disabled={busy}
            onClick={onCancel}
            aria-label="Закрыть"
            className="h-8 w-8 shrink-0"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        <div className="mt-6 flex justify-end gap-2">
          <Button variant="secondary" disabled={busy} onClick={onCancel}>
            {cancelLabel}
          </Button>
          <Button
            variant={danger ? "danger" : "primary"}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? "Выполняю..." : confirmLabel}
          </Button>
        </div>
      </Card>
    </div>
  );
}
