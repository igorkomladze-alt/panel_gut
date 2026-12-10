#!/usr/bin/env bash
# Удалить GutPanel с VPS. По умолчанию данные сохраняются. vps-agent не удаляется.
set -euo pipefail

# A piped `curl | bash` has no neighboring files. Clone the repository, then
# run this same script from that checkout. On disk, source the local copy.
if [[ ! -f "${BASH_SOURCE[0]:-}" ]]; then
  repo="${GUTPANEL_REPO_URL:-https://github.com/igorkomladze-alt/panel_gut.git}"
  command -v git >/dev/null 2>&1 || { printf 'Ошибка: нужен git, чтобы забрать панель.\n' >&2; exit 1; }
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/gutpanel-fetch.XXXXXX")"
  printf 'Клонирую %s\n' "${repo}"
  if ! git clone --depth 1 "${repo}" "${tmp}/src"; then
    rm -rf "${tmp}/src"
    git clone "${repo}" "${tmp}/src"
  fi
  export GUTPANEL_FETCHED_SRC="${tmp}"
  exec bash "${tmp}/src/scripts/uninstall-vps.sh"
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=linux
gutpanel_uninstall
