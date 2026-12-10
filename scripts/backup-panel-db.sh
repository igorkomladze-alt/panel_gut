#!/usr/bin/env bash
set -euo pipefail

# Безопасное горячее резервное копирование SQLite БД GutPanel (через sqlite3 .backup)
# Использование: ./scripts/backup-panel-db.sh [каталог_назначения]

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_PATH="${VPSPANEL_DB_PATH:-${ROOT_DIR}/mac-backend/data/vpspanel.db}"
DEST_DIR="${1:-${VPSPANEL_BACKUP_DIR:-${ROOT_DIR}/mac-backend/data/db-backups}}"
KEEP_LAST="${VPSPANEL_BACKUP_KEEP:-14}"

if [[ ! -f "${DB_PATH}" ]]; then
    echo "Ошибка: файл БД не найден: ${DB_PATH}" >&2
    exit 1
fi

command -v sqlite3 >/dev/null 2>&1 || { echo "Ошибка: требуется sqlite3" >&2; exit 1; }

mkdir -p "${DEST_DIR}"
chmod 700 "${DEST_DIR}"

STAMP="$(date -u +%Y%m%d-%H%M%SZ)"
OUT_FILE="${DEST_DIR}/vpspanel-${STAMP}.db"

sqlite3 "${DB_PATH}" ".timeout 5000" ".backup '${OUT_FILE}'"
chmod 600 "${OUT_FILE}"

# Ротация старых копий
ls -1t "${DEST_DIR}"/vpspanel-*.db 2>/dev/null | tail -n +"$((KEEP_LAST + 1))" | xargs -r rm -f --

echo "[backup] Создана копия: ${OUT_FILE}"
