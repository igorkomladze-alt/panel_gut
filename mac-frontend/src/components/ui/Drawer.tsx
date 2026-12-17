import { type ReactNode } from "react";
import { X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { Button } from "./Button";
import { useDialogA11y } from "./useDialogA11y";

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  headerBadge?: ReactNode;
  footer?: ReactNode;
  widthClass?: string;
  children: ReactNode;
}

export function Drawer({
  open,
  onClose,
  title,
  description,
  headerBadge,
  footer,
  widthClass = "max-w-xl",
  children,
}: DrawerProps) {
  const dialogRef = useDialogA11y(open, onClose);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          ref={dialogRef}
          tabIndex={-1}
          role="dialog"
          aria-modal="true"
          aria-label={title}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18, ease: "easeOut" }}
          className="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-sm outline-none"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) onClose();
          }}
        >
          <motion.aside
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ type: "spring", stiffness: 380, damping: 36 }}
            className={`gut-glass-elevated flex h-full w-full ${widthClass} flex-col border-l border-[var(--border-strong)]`}
          >
            <div className="flex items-start justify-between gap-3 border-b border-[var(--border)] px-6 py-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="truncate text-lg font-semibold tracking-[-0.015em] text-[var(--text)]">
                    {title}
                  </h2>
                  {headerBadge}
                </div>
                {description && (
                  <p className="mt-0.5 truncate text-[13px] text-[var(--text-muted)]">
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
              <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] bg-[var(--surface-2)] px-6 py-3.5">
                {footer}
              </div>
            )}
          </motion.aside>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
