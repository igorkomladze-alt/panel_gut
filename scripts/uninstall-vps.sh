#!/usr/bin/env bash
# Удалить GutPanel с VPS. По умолчанию данные сохраняются. vps-agent не удаляется.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=linux
gutpanel_uninstall
