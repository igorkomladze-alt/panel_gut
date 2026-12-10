#!/usr/bin/env bash
# Удалить GutPanel с Mac. По умолчанию данные сохраняются.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=macos
gutpanel_uninstall
