#!/usr/bin/env bash
set -euo pipefail
echo "Публичная установка на Mac: bash scripts/install-macos.sh"
echo "Эта команда не управляет чужим агентом local.vpspanel.agent."
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "${HERE}/install-macos.sh"
