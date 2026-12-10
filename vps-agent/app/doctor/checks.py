from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import psutil
from pydantic import BaseModel

from app.docker_ctl import DockerController
from app.drivers.base import ServiceDriver
from app.state import AgentState
from app.tools import get_bbr_status


class DoctorCheck(BaseModel):
    id: str
    title: str
    status: Literal["ok", "warn", "fail"]
    summary: str
    recommendation: str = ""
    fix_action: str = ""
    fix_label: str = ""


class DoctorReport(BaseModel):
    overall: Literal["ok", "warn", "fail"]
    checks: list[DoctorCheck]


def run_doctor_checks(
    data_dir: Path,
    docker: DockerController,
    drivers: list[ServiceDriver],
    state: AgentState,
) -> DoctorReport:
    checks: list[DoctorCheck] = []

    # 1. Data dir check
    data_ok = data_dir.is_dir() and os.access(data_dir, os.W_OK)
    checks.append(
        DoctorCheck(
            id="data_dir",
            title="Каталог состояния (/opt/vpspanel/data)",
            status="ok" if data_ok else "fail",
            summary=f"Доступен для записи: {data_dir}" if data_ok else f"Нет прав записи в {data_dir}",
            recommendation="" if data_ok else "Проверьте монтирование /opt/vpspanel/data:/data и права 0700.",
        )
    )

    # 2. Disk usage check
    disk = psutil.disk_usage(str(data_dir if data_dir.exists() else Path("/")))
    if disk.percent < 80:
        disk_status: Literal["ok", "warn", "fail"] = "ok"
        disk_rec = ""
    elif disk.percent < 92:
        disk_status = "warn"
        disk_rec = "Освободите место на диске (например, очистите неиспользуемые образы Docker)."
    else:
        disk_status = "fail"
        disk_rec = "Критически мало свободного места на диске. Возможен сбой Certbot/Docker."
    checks.append(
        DoctorCheck(
            id="disk_space",
            title="Свободное место на диске",
            status=disk_status,
            summary=f"Занято {disk.percent:.1f}% ({disk.free // (1024**3)} ГБ свободно)",
            recommendation=disk_rec,
        )
    )

    # 3. Docker availability check
    docker_ok = docker.is_available()
    checks.append(
        DoctorCheck(
            id="docker_daemon",
            title="Docker daemon",
            status="ok" if docker_ok else "warn",
            summary="Docker доступен" if docker_ok else "Docker socket недоступен в текущем окружении",
            recommendation="" if docker_ok else "Убедитесь, что Docker запущен и проброшен /var/run/docker.sock.",
        )
    )

    # 4. Driver checks
    for drv in drivers:
        st = drv.status(state)
        if not st.enabled:
            checks.append(
                DoctorCheck(
                    id=f"service_{drv.name}",
                    title=drv.title,
                    status="ok",
                    summary="Сервис отключён в конфигурации",
                )
            )
            continue
        if st.running:
            checks.append(
                DoctorCheck(
                    id=f"service_{drv.name}",
                    title=drv.title,
                    status="ok",
                    summary=f"Контейнер {st.container_name} запущен",
                )
            )
        else:
            can_restart = st.state not in {"missing", "unknown"} and st.config_rendered
            checks.append(
                DoctorCheck(
                    id=f"service_{drv.name}",
                    title=drv.title,
                    status="warn",
                    summary=f"Контейнер {st.container_name}: {st.state}; конфиг {'готов' if st.config_rendered else 'не сгенерирован'}",
                    recommendation=f"Примените конфигурацию и запустите {drv.name} из Dashboard.",
                    fix_action=f"restart_service:{drv.name}" if can_restart else "deploy_stack",
                    fix_label=f"Запустить {drv.name}" if can_restart else "Развернуть стек",
                )
            )

    # 5. TCP BBR check
    bbr = get_bbr_status()
    bbr_ok = bool(bbr.get("enabled"))
    checks.append(
        DoctorCheck(
            id="tcp_bbr",
            title="Ускорение TCP BBR",
            status="ok" if bbr_ok else "warn",
            summary=f"Алгоритм: {bbr.get('current', 'unknown')} (qdisc: {bbr.get('default_qdisc', 'unknown')})",
            recommendation="" if bbr_ok else "Включите TCP BBR для лучшей скорости и стабильности REALITY.",
            fix_action="" if bbr_ok else "enable_bbr",
            fix_label="" if bbr_ok else "Включить BBR",
        )
    )

    if any(c.status == "fail" for c in checks):
        overall: Literal["ok", "warn", "fail"] = "fail"
    elif any(c.status == "warn" for c in checks):
        overall = "warn"
    else:
        overall = "ok"

    return DoctorReport(overall=overall, checks=checks)
