#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="${ROOT_DIR}/mac-backend"
FRONTEND_DIR="${ROOT_DIR}/mac-frontend"

command -v uv >/dev/null 2>&1 || { echo "Ошибка: требуется uv" >&2; exit 1; }
command -v npm >/dev/null 2>&1 || { echo "Ошибка: требуется npm" >&2; exit 1; }

if [[ ! -d "${FRONTEND_DIR}/node_modules" ]]; then
    echo "[dev] Устанавливаю зависимости mac-frontend..."
    (cd "${FRONTEND_DIR}" && npm install)
fi

echo "[dev] Синхронизирую зависимости mac-backend..."
(cd "${BACKEND_DIR}" && uv sync --quiet)

cleanup() {
    echo ""
    echo "[dev] Останавливаю сервисы..."
    kill 0 2>/dev/null || true
}
trap cleanup EXIT INT TERM

BACKEND_PORT="${VPSPANEL_PORT:-8797}"
FRONTEND_PORT="${VPSPANEL_UI_PORT:-5173}"
DEV_DB_PATH="${VPSPANEL_DB_PATH:-${BACKEND_DIR}/data/dev/vpspanel-dev.db}"
mkdir -p "$(dirname "${DEV_DB_PATH}")"

echo "[dev] БД разработки: ${DEV_DB_PATH} (боевая БД и tunnels.json не затрагиваются)"
echo "[dev] Запускаю mac-backend на http://127.0.0.1:${BACKEND_PORT} ..."
(cd "${BACKEND_DIR}" && VPSPANEL_PORT="${BACKEND_PORT}" VPSPANEL_DB_PATH="${DEV_DB_PATH}" uv run uvicorn app.main:app --host 127.0.0.1 --port "${BACKEND_PORT}" --reload) &

echo "[dev] Запускаю mac-frontend на http://127.0.0.1:${FRONTEND_PORT} ..."
(cd "${FRONTEND_DIR}" && VPSPANEL_PORT="${BACKEND_PORT}" npm run dev -- --host 127.0.0.1 --port "${FRONTEND_PORT}") &

wait
