from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass


@dataclass
class ContainerStatus:
    name: str
    exists: bool
    running: bool
    state: str
    image: str = ""


class DockerController:
    """Safe wrapper around Docker CLI (no shell=True) with short-lived batch caching."""

    def __init__(self, docker_binary: str = "docker", cache_ttl: float = 3.0) -> None:
        self.docker_binary = docker_binary
        self.cache_ttl = cache_ttl
        self._ps_cache: tuple[float, dict[str, ContainerStatus]] | None = None
        self._avail_cache: tuple[float, bool] | None = None

    def invalidate_cache(self) -> None:
        self._ps_cache = None
        self._avail_cache = None

    def is_available(self) -> bool:
        now = time.monotonic()
        if self._avail_cache is not None and (now - self._avail_cache[0]) < 10.0:
            return self._avail_cache[1]
        if shutil.which(self.docker_binary) is None:
            self._avail_cache = (now, False)
            return False
        res = self._run(["info", "--format", "{{.ServerVersion}}"], timeout=5)
        ok = res.returncode == 0
        self._avail_cache = (now, ok)
        return ok

    def _run(self, args: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [self.docker_binary, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return subprocess.CompletedProcess(
                args=[self.docker_binary, *args],
                returncode=1,
                stdout="",
                stderr=str(exc),
            )

    def _list_all_containers(self) -> dict[str, ContainerStatus] | None:
        """Fetch all containers in a single `docker ps -a` call (cached for cache_ttl seconds)."""
        now = time.monotonic()
        if self._ps_cache is not None and (now - self._ps_cache[0]) < self.cache_ttl:
            return self._ps_cache[1]
        if shutil.which(self.docker_binary) is None:
            return None

        res = self._run(
            ["ps", "-a", "--format", "{{.Names}}|{{.State}}|{{.Image}}"],
            timeout=5,
        )
        if res.returncode != 0:
            return None

        mapping: dict[str, ContainerStatus] = {}
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line or "|" not in line:
                continue
            parts = line.split("|", 2)
            name = parts[0].strip()
            state = parts[1].strip() if len(parts) > 1 else "unknown"
            image = parts[2].strip() if len(parts) > 2 else ""
            if name:
                mapping[name] = ContainerStatus(
                    name=name,
                    exists=True,
                    running=(state == "running"),
                    state=state,
                    image=image,
                )
        self._ps_cache = (now, mapping)
        return mapping

    def inspect_container(self, container_name: str) -> ContainerStatus:
        all_containers = self._list_all_containers()
        if all_containers is not None:
            found = all_containers.get(container_name)
            if found is not None:
                return found
            return ContainerStatus(
                name=container_name,
                exists=False,
                running=False,
                state="missing",
            )

        res = self._run(
            ["inspect", "--format", "{{.State.Status}}|{{.Config.Image}}", container_name],
            timeout=5,
        )
        if res.returncode != 0:
            return ContainerStatus(
                name=container_name,
                exists=False,
                running=False,
                state="missing",
            )
        parts = res.stdout.strip().split("|", 1)
        state = parts[0] if parts else "unknown"
        image = parts[1] if len(parts) > 1 else ""
        return ContainerStatus(
            name=container_name,
            exists=True,
            running=(state == "running"),
            state=state,
            image=image,
        )

    def action(self, container_name: str, verb: str) -> tuple[bool, str]:
        if verb not in {"start", "stop", "restart"}:
            return False, f"Неподдерживаемое действие: {verb}"
        res = self._run([verb, container_name], timeout=30)
        self.invalidate_cache()
        if res.returncode != 0:
            return False, (res.stderr or res.stdout or "Docker error").strip()
        return True, f"Контейнер {container_name}: {verb} выполнен"
