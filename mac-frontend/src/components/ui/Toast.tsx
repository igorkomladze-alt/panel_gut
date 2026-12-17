import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";

export type ToastTone = "ok" | "err" | "warn" | "info";

interface ToastItem {
  id: number;
  tone: ToastTone;
  message: string;
}

interface ToastContextValue {
  push: (tone: ToastTone, message: string, durationMs?: number) => void;
  ok: (message: string) => void;
  err: (message: string) => void;
  warn: (message: string) => void;
  info: (message: string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

let nextToastId = 1;

const TONE_STYLE: Record<
  ToastTone,
  { border: string; iconColor: string; Icon: typeof Info }
> = {
  ok: {
    border: "border-[var(--ok-border)]",
    iconColor: "text-[var(--ok)]",
    Icon: CheckCircle2,
  },
  err: {
    border: "border-[var(--err-border)]",
    iconColor: "text-[var(--err)]",
    Icon: XCircle,
  },
  warn: {
    border: "border-[var(--warn-border)]",
    iconColor: "text-[var(--warn)]",
    Icon: AlertTriangle,
  },
  info: {
    border: "border-[var(--accent-border)]",
    iconColor: "text-[var(--accent)]",
    Icon: Info,
  },
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const push = useCallback(
    (tone: ToastTone, message: string, durationMs = 4500) => {
      const id = nextToastId++;
      setToasts((prev) => [...prev.slice(-3), { id, tone, message }]);
      if (durationMs > 0) {
        window.setTimeout(() => dismiss(id), durationMs);
      }
    },
    [dismiss]
  );

  const value = useMemo<ToastContextValue>(
    () => ({
      push,
      ok: (msg) => push("ok", msg, 4200),
      err: (msg) => push("err", msg, 6500),
      warn: (msg) => push("warn", msg, 5200),
      info: (msg) => push("info", msg, 4000),
    }),
    [push]
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed right-5 bottom-5 z-50 flex w-full max-w-sm flex-col gap-2"
      >
        <AnimatePresence initial={false}>
          {toasts.map((t) => {
            const { border, iconColor, Icon } = TONE_STYLE[t.tone];
            return (
              <motion.div
                key={t.id}
                layout
                initial={{ opacity: 0, y: 14, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 8, scale: 0.96 }}
                transition={{ type: "spring", stiffness: 460, damping: 34 }}
                className={`gut-glass-elevated pointer-events-auto flex items-start gap-2.5 rounded-[var(--radius-md)] border px-3.5 py-3 text-[13px] text-[var(--text)] ${border}`}
              >
                <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${iconColor}`} />
                <p className="min-w-0 flex-1 leading-snug">{t.message}</p>
                <button
                  type="button"
                  aria-label="Закрыть уведомление"
                  onClick={() => dismiss(t.id)}
                  className="rounded p-0.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error("useToast must be used within ToastProvider");
  }
  return ctx;
}
