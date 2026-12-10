#!/usr/bin/env bash
# Обновить GutPanel на VPS, сохранив базу и список серверов.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=linux
gutpanel_update
