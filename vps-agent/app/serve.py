from __future__ import annotations

import os
import socket
import stat

import uvicorn

from app.config import get_agent_settings


def main() -> None:
    config = uvicorn.Config(
        "app.main:app", host="127.0.0.1", port=int(os.environ.get("VPSAGENT_PORT", "7777"))
    )
    socket_path = get_agent_settings().data_dir / "agent.sock"
    directory = socket_path.parent.stat()
    if directory.st_uid != os.geteuid() or directory.st_mode & 0o077:
        raise RuntimeError("The local agent socket requires a private data directory.")

    with config.bind_socket() as tcp, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as local:
        if socket_path.exists() and stat.S_ISSOCK(socket_path.lstat().st_mode):
            # The installer stops the old container before starting the replacement.
            socket_path.unlink()
        local.bind(str(socket_path))
        try:
            socket_path.chmod(0o600)
            uvicorn.Server(config).run(sockets=[tcp, local])
        finally:
            socket_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
