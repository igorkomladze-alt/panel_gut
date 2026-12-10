#!/usr/bin/env bash
# Установить GutPanel на Linux VPS. Команду можно выполнить из любого каталога.
set -euo pipefail

# A piped `curl | bash` has no neighboring files. Clone the repository, then
# run this same script from that checkout. On disk, source the local copy.
if [[ ! -f "${BASH_SOURCE[0]:-}" ]]; then
  # Pinned release. The clone does not follow the moving main branch.
  release="${GUTPANEL_RELEASE:-v0.4.1}"
  repo="${GUTPANEL_REPO_URL:-https://github.com/igorkomladze-alt/panel_gut.git}"
  command -v git >/dev/null 2>&1 || { printf 'Ошибка: нужен git, чтобы забрать панель.\n' >&2; exit 1; }
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/gutpanel-fetch.XXXXXX")"
  printf 'Клонирую %s (%s)\n' "${repo}" "${release}"
  if ! git clone --depth 1 --branch "${release}" "${repo}" "${tmp}/src"; then
    rm -rf "${tmp}/src"
    git clone --branch "${release}" "${repo}" "${tmp}/src"
  fi
  export GUTPANEL_FETCHED_SRC="${tmp}"
  exec bash "${tmp}/src/scripts/install-vps.sh"
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=linux
gutpanel_install
