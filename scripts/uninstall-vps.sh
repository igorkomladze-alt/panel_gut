#!/usr/bin/env bash
# Удалить GutPanel с VPS. По умолчанию данные сохраняются. vps-agent не удаляется.
set -euo pipefail

# A piped command fetches only the requested release tag. On disk, use the local checkout.
if [[ ! -f "${BASH_SOURCE[0]:-}" ]]; then
  release="${GUTPANEL_RELEASE:-v0.4.4-a}"
  repo="${GUTPANEL_REPO_URL:-https://github.com/igorkomladze-alt/panel_gut.git}"
  command -v git >/dev/null 2>&1 || { printf 'Ошибка: нужен git, чтобы забрать панель.\n' >&2; exit 1; }
  ref="refs/tags/${release}"
  git check-ref-format "${ref}"
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/gutpanel-fetch.XXXXXX")"
  trap 'rm -rf -- "${tmp}"' EXIT
  printf 'Загружаю релиз %s из %s\n' "${release}" "${repo}"
  git init --quiet "${tmp}/src"
  git -C "${tmp}/src" fetch --quiet --depth=1 --no-tags -- "${repo}" "${ref}:${ref}"
  git -C "${tmp}/src" checkout --quiet --detach "${ref}^{commit}"
  export GUTPANEL_FETCHED_SRC="${tmp}"
  exec bash "${tmp}/src/scripts/uninstall-vps.sh"
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib/common.sh"
export GUTPANEL_PLATFORM=linux
gutpanel_uninstall
