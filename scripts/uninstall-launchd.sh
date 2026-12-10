#!/usr/bin/env bash
set -euo pipefail
echo "Публичное удаление на Mac: bash scripts/uninstall-macos.sh"
echo "Эта команда не останавливает чужой агент local.vpspanel.agent."
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "${HERE}/uninstall-macos.sh"
