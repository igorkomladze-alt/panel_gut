import { useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleDashed,
  Loader2,
  ShieldAlert,
  Terminal,
  X,
} from "lucide-react";
import type { InstallJobStatus, JobStep } from "../types";

interface InstallProgressBarProps {
  job: InstallJobStatus | null;
  onDismiss: () => void;
}

function StepIcon({ status }: { status: JobStep["status"] }) {
  if (status === "ok") {
    return <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />;
  }
  if (status === "fail") {
    return <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />;
  }
  if (status === "running") {
    return <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-indigo-500" />;
  }
  return <CircleDashed className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400" />;
}

export function InstallProgressBar({ job, onDismiss }: InstallProgressBarProps) {
  const [expanded, setExpanded] = useState(false);
  const [showLogsInModal, setShowLogsInModal] = useState(false);
  const logEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (expanded && logEndRef.current) {
      logEndRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [expanded, job?.logs.length]);

  useEffect(() => {
    if (job?.status === "running") {
      setShowLogsInModal(false);
    }
  }, [job?.job_id, job?.status]);

  if (!job) return null;

  // Finished modal ("Готово" / "Ошибка" + кнопка "Закрыть")
  if (job.status === "done" || job.status === "error") {
    const isOk = job.status === "done";
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
        <div className="flex max-h-[85vh] w-full max-w-lg flex-col rounded-2xl border border-zinc-200 bg-white shadow-2xl dark:border-zinc-800 dark:bg-zinc-950">
          <div className="flex items-start justify-between gap-3 border-b border-zinc-200 px-6 py-4 dark:border-zinc-800">
            <div className="flex items-center gap-3">
              {isOk ? (
                <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-500">
                  <CheckCircle2 className="h-6 w-6" />
                </div>
              ) : (
                <div className="flex h-10 w-10 items-center justify-center rounded-full bg-rose-500/15 text-rose-500">
                  <ShieldAlert className="h-6 w-6" />
                </div>
              )}
              <div>
                <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                  {isOk ? "Готово" : "Операция завершена с ошибкой"}
                </h2>
                <p className="text-xs text-zinc-500 dark:text-zinc-400">
                  {job.server_name} ({job.ssh_alias})
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onDismiss}
              aria-label="Закрыть окно"
              className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="space-y-3 overflow-y-auto px-6 py-4">
            {job.error && (
              <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                {job.error}
              </div>
            )}

            <div className="space-y-1.5">
              {job.steps.map((step) => (
                <div
                  key={step.id}
                  className="flex items-start gap-2.5 rounded-lg border border-zinc-200/80 bg-zinc-50/70 px-3 py-2 dark:border-zinc-800 dark:bg-zinc-900/60"
                >
                  <StepIcon status={step.status} />
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium text-zinc-900 dark:text-zinc-100">
                      {step.title}
                    </div>
                    {step.detail && (
                      <div className="mt-0.5 break-words text-[11px] text-zinc-500 dark:text-zinc-400">
                        {step.detail}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {job.logs.length > 0 && (
              <div>
                <button
                  type="button"
                  onClick={() => setShowLogsInModal((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
                >
                  <Terminal className="h-3.5 w-3.5" />
                  {showLogsInModal ? "Скрыть журнал" : `Показать журнал (${job.logs.length})`}
                </button>
                {showLogsInModal && (
                  <pre className="mt-2 max-h-40 overflow-auto rounded-lg bg-zinc-950 p-3 font-mono text-[11px] leading-relaxed text-zinc-200">
                    {job.logs.join("\n")}
                  </pre>
                )}
              </div>
            )}
          </div>

          <div className="flex justify-end border-t border-zinc-200 px-6 py-3 dark:border-zinc-800">
            <button
              type="button"
              onClick={onDismiss}
              className="rounded-lg bg-zinc-900 px-5 py-2 text-xs font-medium text-white hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-300"
            >
              Закрыть
            </button>
          </div>
        </div>
      </div>
    );
  }

  // Bottom progress bar while installation is running
  return (
    <div className="fixed right-4 bottom-4 left-4 z-40 md:left-72">
      <div className="mx-auto max-w-3xl overflow-hidden rounded-2xl border border-zinc-200 bg-white/95 shadow-2xl backdrop-blur-md dark:border-zinc-800 dark:bg-zinc-900/95">
        {expanded && (
          <div className="max-h-[55vh] space-y-3 overflow-y-auto border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                Ход установки · {job.server_name} ({job.ssh_alias})
              </span>
              <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">
                {job.progress}%
              </span>
            </div>

            <div className="grid gap-1.5 sm:grid-cols-2">
              {job.steps.map((step) => (
                <div
                  key={step.id}
                  className={`flex items-start gap-2 rounded-lg border px-2.5 py-2 ${
                    step.status === "running"
                      ? "border-indigo-500/50 bg-indigo-500/10"
                      : "border-zinc-200/80 bg-zinc-50/70 dark:border-zinc-800 dark:bg-zinc-950/60"
                  }`}
                >
                  <StepIcon status={step.status} />
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium text-zinc-900 dark:text-zinc-100">
                      {step.title}
                    </div>
                    {step.detail && (
                      <div className="mt-0.5 break-words text-[11px] text-zinc-500 dark:text-zinc-400">
                        {step.detail}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {job.logs.length > 0 && (
              <div className="rounded-lg bg-zinc-950 p-2.5">
                <div className="mb-1 flex items-center gap-1.5 text-[10px] font-medium tracking-wider text-zinc-400 uppercase">
                  <Terminal className="h-3 w-3" />
                  Что делается сейчас
                </div>
                <div className="max-h-32 overflow-y-auto font-mono text-[11px] leading-relaxed text-zinc-200">
                  {job.logs.map((line, i) => (
                    <div key={i}>{line}</div>
                  ))}
                  <div ref={logEndRef} />
                </div>
              </div>
            )}
          </div>
        )}

        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full items-center gap-3 px-4 py-3 text-left transition hover:bg-zinc-50 dark:hover:bg-zinc-800/60"
        >
          <Loader2 className="h-4 w-4 shrink-0 animate-spin text-indigo-500" />
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                Установка на «{job.server_name}»: {job.current_step_title || "выполняется..."}
              </span>
              <span className="font-mono text-xs font-medium text-indigo-600 dark:text-indigo-400">
                {job.progress}%
              </span>
            </div>
            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800">
              <div
                className="h-full rounded-full bg-indigo-500 transition-all duration-500"
                style={{ width: `${job.progress}%` }}
              />
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1 text-xs text-zinc-500 dark:text-zinc-400">
            <span className="hidden sm:inline">{expanded ? "Свернуть" : "Подробнее"}</span>
            {expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
          </div>
        </button>
      </div>
    </div>
  );
}
