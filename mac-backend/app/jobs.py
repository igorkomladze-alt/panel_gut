from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


JobStepStatus = Literal["pending", "running", "ok", "fail", "skipped"]
JobStatus = Literal["running", "done", "error"]


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ts_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


class JobStep(BaseModel):
    id: str
    title: str
    status: JobStepStatus = "pending"
    detail: str = ""


class InstallJobStatus(BaseModel):
    job_id: str
    server_id: str
    server_name: str
    ssh_alias: str
    status: JobStatus = "running"
    progress: int = 0
    current_step_title: str = ""
    steps: list[JobStep] = Field(default_factory=list)
    logs: list[str] = Field(default_factory=list)
    error: str | None = None
    started_at: str = Field(default_factory=_utc_iso)
    finished_at: str | None = None


class InstallJobManager:
    """In-memory tracker for live VPS installation/bootstrap progress."""

    def __init__(self, max_history: int = 20) -> None:
        self._jobs: dict[str, InstallJobStatus] = {}
        self._order: list[str] = []
        self._max_history = max_history

    def create_job(
        self,
        *,
        server_id: str,
        server_name: str,
        ssh_alias: str,
        planned_steps: list[tuple[str, str]],
        start_log: str | None = None,
    ) -> InstallJobStatus:
        job_id = uuid.uuid4().hex[:12]
        steps = [JobStep(id=sid, title=title, status="pending") for sid, title in planned_steps]
        job = InstallJobStatus(
            job_id=job_id,
            server_id=server_id,
            server_name=server_name,
            ssh_alias=ssh_alias,
            status="running",
            progress=2,
            current_step_title=steps[0].title if steps else "Подготовка...",
            steps=steps,
            logs=[f"[{_ts_hms()}] {start_log or f'Запуск установки на {server_name} ({ssh_alias})'}"],
        )
        self._jobs[job_id] = job
        self._order.append(job_id)
        while len(self._order) > self._max_history:
            oldest = self._order.pop(0)
            if oldest in self._jobs and self._jobs[oldest].status != "running":
                self._jobs.pop(oldest, None)
        return job

    def get_job(self, job_id: str) -> InstallJobStatus | None:
        return self._jobs.get(job_id)

    def list_jobs(self) -> list[InstallJobStatus]:
        return [self._jobs[jid] for jid in reversed(self._order) if jid in self._jobs]

    def _recompute_progress(self, job: InstallJobStatus) -> None:
        if not job.steps:
            return
        total = len(job.steps)
        completed = sum(1 for s in job.steps if s.status in {"ok", "fail", "skipped"})
        running = sum(1 for s in job.steps if s.status == "running")
        if job.status in {"done", "error"}:
            job.progress = 100
        else:
            raw = int(((completed + 0.35 * running) / total) * 100)
            job.progress = max(3, min(97, raw))

    def mark_step_running(self, job_id: str, step_id: str, message: str = "") -> None:
        job = self._jobs.get(job_id)
        if not job:
            return
        for step in job.steps:
            if step.id == step_id:
                step.status = "running"
                if message:
                    step.detail = message
                job.current_step_title = step.title
                job.logs.append(f"[{_ts_hms()}] ▸ {step.title}" + (f": {message}" if message else ""))
                break
        self._recompute_progress(job)

    def mark_step_done(
        self,
        job_id: str,
        step_id: str,
        status: Literal["ok", "fail", "skipped"],
        detail: str = "",
        title: str | None = None,
    ) -> None:
        job = self._jobs.get(job_id)
        if not job:
            return
        for step in job.steps:
            if step.id == step_id:
                if title:
                    step.title = title
                step.status = status
                step.detail = detail
                icon = "✓" if status == "ok" else ("✗" if status == "fail" else "–")
                job.logs.append(f"[{_ts_hms()}] {icon} {step.title}" + (f" — {detail}" if detail else ""))
                break
        self._recompute_progress(job)

    def append_log(self, job_id: str, message: str) -> None:
        job = self._jobs.get(job_id)
        if not job:
            return
        job.logs.append(f"[{_ts_hms()}] {message}")

    def finish_job(
        self,
        job_id: str,
        *,
        ok: bool,
        error: str | None = None,
        done_log: str | None = None,
    ) -> None:
        job = self._jobs.get(job_id)
        if not job:
            return
        for step in job.steps:
            if step.status in {"pending", "running"}:
                step.status = "skipped"
                if not step.detail:
                    step.detail = "Остановлено из-за предыдущей ошибки"
        job.status = "done" if ok else "error"
        job.error = error
        job.progress = 100
        job.finished_at = _utc_iso()
        job.current_step_title = "Готово" if ok else "Завершено с ошибкой"
        if ok:
            job.logs.append(f"[{_ts_hms()}] ✓ {done_log or 'Установка успешно завершена'}")
        else:
            job.logs.append(f"[{_ts_hms()}] ✗ Операция завершена с ошибкой: {error or 'см. шаги выше'}")
