#!/usr/bin/env bash
# Установить GutPanel на Mac. Команду можно выполнить из любого каталога.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=macos
gutpanel_install
