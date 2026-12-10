#!/usr/bin/env bash
# Shared install, update and removal for the public GutPanel package.
# The panel files live in $GUTPANEL_HOME/app. The database and protected-hosts.json
# live in $GUTPANEL_HOME/state and are not replaced by an update.

set -euo pipefail

if [[ -n "${GUTPANEL_FETCHED_SRC:-}" ]]; then
  trap 'rm -rf "${GUTPANEL_FETCHED_SRC}"' EXIT
fi

gutpanel_agent_install_allowed() {
  [[ "$(uname -s)" == "Linux" && "$(id -u)" -eq 0 ]]
}

gutpanel_platform() {
  if [[ -n "${GUTPANEL_PLATFORM:-}" ]]; then
    printf '%s\n' "${GUTPANEL_PLATFORM}"
    return
  fi
  case "$(uname -s)" in
    Darwin) printf '%s\n' macos ;;
    *) printf '%s\n' linux ;;
  esac
}

gutpanel_home() {
  if [[ -n "${GUTPANEL_HOME:-}" ]]; then
    printf '%s\n' "${GUTPANEL_HOME}"
    return
  fi
  if [[ "$(gutpanel_platform)" == "linux" && "$(id -u)" -eq 0 ]]; then
    printf '%s\n' /opt/gutpanel
    return
  fi
  printf '%s\n' "${HOME}/.local/share/gutpanel"
}

gutpanel_prepare_paths() {
  PLATFORM="$(gutpanel_platform)"
  HOME_DIR="$(gutpanel_home)"
  APP_DIR="${HOME_DIR}/app"
  STATE_DIR="${HOME_DIR}/state"
  BACKUP_DIR="${HOME_DIR}/backups"
  SERVICE_DIR="${HOME_DIR}/service"
  PID_FILE="${SERVICE_DIR}/panel.pid"
  LOG_FILE="${SERVICE_DIR}/panel.log"
  LOCK_FILE="${STATE_DIR}/update.lock"
  DB_PATH="${STATE_DIR}/vpspanel.db"
  HOSTS_PATH="${STATE_DIR}/protected-hosts.json"
  MARKER_PATH="${STATE_DIR}/install.json"
  PORT="${GUTPANEL_PORT:-8797}"
  LABEL="local.gutpanel.panel"
  UNIT_NAME="gutpanel.service"
  if [[ -n "${GUTPANEL_LAUNCH_AGENTS:-}" ]]; then
    LAUNCH_AGENTS="${GUTPANEL_LAUNCH_AGENTS}"
  else
    LAUNCH_AGENTS="${HOME}/Library/LaunchAgents"
  fi
  PLIST_PATH="${LAUNCH_AGENTS}/${LABEL}.plist"
}

gutpanel_say() {
  printf '%s\n' "$*"
}

gutpanel_die() {
  printf 'Ошибка: %s\n' "$*" >&2
  exit 1
}

# A controlling terminal is not the same as a readable /dev/tty node.
# Opening /dev/tty without one prints "No such device or address".
gutpanel_have_tty() {
  if [[ -r /proc/self/stat ]]; then
    local rest tty_nr
    rest="$(sed -n 's/.*) //p' /proc/self/stat)"
    tty_nr="$(printf '%s\n' "${rest}" | awk '{print $5}')"
    [[ -n "${tty_nr}" && "${tty_nr}" != "0" ]]
    return
  fi
  local tty=""
  tty="$(ps -p "$$" -o tty= 2>/dev/null || true)"
  tty="${tty#"${tty%%[![:space:]]*}"}"
  tty="${tty%"${tty##*[![:space:]]}"}"
  [[ -n "${tty}" && "${tty}" != "?" && "${tty}" != "??" ]]
}

gutpanel_read_tty() {
  local reply=""
  if ! gutpanel_have_tty; then
    printf '%s\n' ""
    return 1
  fi
  if ! IFS= read -r reply < /dev/tty; then
    printf '%s\n' ""
    return 1
  fi
  printf '%s\n' "${reply}"
}

gutpanel_login_name() {
  if [[ -n "${USER:-}" ]]; then
    printf '%s\n' "${USER}"
    return
  fi
  local name=""
  name="$(id -un 2>/dev/null || true)"
  if [[ -z "${name}" ]]; then
    name="user"
  fi
  printf '%s\n' "${name}"
}

# «Да» в README — это полный ответ, не только первая буква.
gutpanel_is_yes() {
  local reply="$1"
  reply="${reply%$'\r'}"
  reply="${reply#"${reply%%[![:space:]]*}"}"
  reply="${reply%"${reply##*[![:space:]]}"}"
  case "${reply}" in
    д|Д|y|Y|да|Да|ДА|yes|Yes|YES) return 0 ;;
    *) return 1 ;;
  esac
}

gutpanel_source_dir() {
  if [[ -n "${GUTPANEL_SOURCE:-}" ]]; then
    printf '%s\n' "${GUTPANEL_SOURCE}"
    return
  fi
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  printf '%s\n' "${here}"
}

gutpanel_need_cmd() {
  command -v "$1" >/dev/null 2>&1
}

gutpanel_prefer_installed_tools() {
  if [[ -d "${HOME}/.local/bin" ]]; then
    case ":${PATH}:" in
      *":${HOME}/.local/bin:"*) ;;
      *) export PATH="${HOME}/.local/bin:${PATH}" ;;
    esac
  fi
  if [[ -d "${HOME}/.local/node/bin" ]]; then
    case ":${PATH}:" in
      *":${HOME}/.local/node/bin:"*) ;;
      *) export PATH="${HOME}/.local/node/bin:${PATH}" ;;
    esac
  fi
}

gutpanel_python_ready() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'
}

# Prints a comma-separated list. Status 1 means nothing is missing.
gutpanel_missing_packages() {
  local missing=()
  gutpanel_python_ready || missing+=("Python 3.12")
  gutpanel_need_cmd node || missing+=("Node.js")
  gutpanel_need_cmd npm || missing+=("npm")
  gutpanel_need_cmd uv || missing+=("uv")
  gutpanel_need_cmd curl || missing+=("curl")
  gutpanel_need_cmd rsync || missing+=("rsync")
  if [[ ${#missing[@]} -eq 0 ]]; then
    return 1
  fi
  local joined="" item
  for item in "${missing[@]}"; do
    if [[ -z "${joined}" ]]; then
      joined="${item}"
    else
      joined="${joined}, ${item}"
    fi
  done
  printf '%s\n' "${joined}"
}

gutpanel_install_with_package_manager() {
  local pkg="$1"
  if [[ "$(uname -s)" == "Darwin" ]] && gutpanel_need_cmd brew; then
    brew install "${pkg}"
    return
  fi
  if [[ "$(uname -s)" == "Linux" && "$(id -u)" -eq 0 ]] && gutpanel_need_cmd apt-get; then
    DEBIAN_FRONTEND=noninteractive apt-get update -y
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${pkg}"
    return
  fi
  gutpanel_die "Пакет ${pkg} не найден, а поставить его отсюда нельзя: нужен Homebrew на Mac или apt от root на Linux."
}

gutpanel_install_uv() {
  gutpanel_need_cmd curl || gutpanel_install_with_package_manager curl
  mkdir -p "${HOME}/.local/bin"
  INSTALLER_NO_MODIFY_PATH=1 UV_INSTALL_DIR="${HOME}/.local/bin" \
    sh -c 'curl -fsSL https://astral.sh/uv/install.sh | sh'
  export PATH="${HOME}/.local/bin:${PATH}"
}

gutpanel_install_python() {
  gutpanel_need_cmd uv || gutpanel_install_uv
  uv python install 3.12
  local py
  py="$(uv python find 3.12)"
  [[ -n "${py}" && -x "${py}" ]] || gutpanel_die "uv не показал исполняемый Python 3.12."
  mkdir -p "${HOME}/.local/bin"
  ln -sfn "${py}" "${HOME}/.local/bin/python3"
  export PATH="${HOME}/.local/bin:${PATH}"
}

gutpanel_install_node() {
  gutpanel_need_cmd curl || gutpanel_install_with_package_manager curl
  local os arch ver url dest
  os="$(uname -s | tr '[:upper:]' '[:lower:]')"
  case "$(uname -m)" in
    x86_64|amd64) arch="x64" ;;
    aarch64|arm64) arch="arm64" ;;
    *) gutpanel_die "Для процессора $(uname -m) готовой сборки Node.js нет." ;;
  esac
  ver="${GUTPANEL_NODE_VERSION:-v22.24.0}"
  url="https://nodejs.org/dist/${ver}/node-${ver}-${os}-${arch}.tar.gz"
  dest="${HOME}/.local/node"
  rm -rf "${dest}"
  mkdir -p "${dest}"
  curl -fsSL "${url}" | tar -xz -C "${dest}" --strip-components=1
  export PATH="${dest}/bin:${PATH}"
}

gutpanel_install_selected() {
  local list="$1"
  case ", ${list}," in
    *", curl,"*) gutpanel_need_cmd curl || gutpanel_install_with_package_manager curl ;;
  esac
  case ", ${list}," in
    *", uv,"*) gutpanel_need_cmd uv || gutpanel_install_uv ;;
  esac
  case ", ${list}," in
    *", Python 3.12,"*) gutpanel_python_ready || gutpanel_install_python ;;
  esac
  case ", ${list}," in
    *", Node.js,"*|*", npm,"*)
      if ! gutpanel_need_cmd node || ! gutpanel_need_cmd npm; then
        gutpanel_install_node
      fi
      ;;
  esac
  case ", ${list}," in
    *", rsync,"*) gutpanel_need_cmd rsync || gutpanel_install_with_package_manager rsync ;;
  esac
}

gutpanel_ensure_tools() {
  gutpanel_prefer_installed_tools
  local missing=""
  if ! missing="$(gutpanel_missing_packages)"; then
    return
  fi
  gutpanel_say "Для запуска панели не хватает: ${missing}."
  gutpanel_say "Установить только эти пакеты? [д/Н]"
  local reply=""
  reply="$(gutpanel_read_tty || true)"
  if ! gutpanel_is_yes "${reply}"; then
    gutpanel_die "Пакеты не установлены. Установка панели не начата."
  fi
  gutpanel_install_selected "${missing}"
  gutpanel_prefer_installed_tools
  if missing="$(gutpanel_missing_packages)"; then
    gutpanel_die "После установки всё ещё нет: ${missing}."
  fi
}

gutpanel_copy_tree() {
  local src="$1"
  local dest="$2"
  mkdir -p "${dest}"
  rsync -a --delete \
    --exclude '.git/' \
    --exclude '.venv/' \
    --exclude 'node_modules/' \
    --exclude 'mac-frontend/dist/' \
    --exclude '__pycache__/' \
    --exclude '.pytest_cache/' \
    --exclude '*.db' \
    --exclude 'state/' \
    "${src}/" "${dest}/"
}

gutpanel_build() {
  gutpanel_say "Собираю интерфейс и окружение backend."
  (cd "${APP_DIR}/mac-frontend" && npm ci && npm run build)
  (cd "${APP_DIR}/mac-backend" && uv sync --frozen)
}

gutpanel_write_hosts_if_missing() {
  mkdir -p "${STATE_DIR}"
  chmod 700 "${STATE_DIR}"
  if [[ ! -f "${HOSTS_PATH}" ]]; then
    cat > "${HOSTS_PATH}" <<'EOF'
{
  "forbidden_ips": [],
  "forbidden_domains": [],
  "forbidden_aliases": [],
  "shared_hosts": [],
  "shared_project_domains": []
}
EOF
    chmod 600 "${HOSTS_PATH}"
  fi
}

gutpanel_port_busy() {
  if gutpanel_need_cmd lsof; then
    lsof -nP -iTCP:"${PORT}" -sTCP:LISTEN >/dev/null 2>&1
    return
  fi
  return 1
}

gutpanel_our_pid() {
  if [[ -f "${PID_FILE}" ]]; then
    local pid
    pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
    if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
      printf '%s\n' "${pid}"
      return
    fi
  fi
  printf '%s\n' ""
}

gutpanel_stop_panel() {
  local pid
  pid="$(gutpanel_our_pid)"
  if [[ -n "${pid}" ]]; then
    kill "${pid}" 2>/dev/null || true
    local i
    for i in 1 2 3 4 5; do
      kill -0 "${pid}" 2>/dev/null || break
      sleep 0.2
    done
    kill -9 "${pid}" 2>/dev/null || true
  fi
  rm -f "${PID_FILE}"
  if [[ "$(uname -s)" == "Darwin" ]] && gutpanel_need_cmd launchctl; then
    local uid
    uid="$(id -u)"
    launchctl bootout "gui/${uid}/${LABEL}" >/dev/null 2>&1 || true
  fi
  rm -f "${PLIST_PATH}"
  if [[ -f "${SERVICE_DIR}/systemd.flag" ]] && gutpanel_need_cmd systemctl; then
    systemctl disable --now "${UNIT_NAME}" >/dev/null 2>&1 || true
    rm -f "/etc/systemd/system/${UNIT_NAME}"
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  if [[ -d "${SERVICE_DIR}" ]]; then
    rm -f "${SERVICE_DIR}/${UNIT_NAME}" "${SERVICE_DIR}/systemd.flag"
  fi
}

gutpanel_start_panel() {
  mkdir -p "${SERVICE_DIR}"
  gutpanel_stop_panel
  if [[ "${GUTPANEL_FAIL_START:-}" == "1" ]]; then
    export GUTPANEL_FAIL_START=0
    gutpanel_say "Проверка: запуск новой версии специально прерван."
    return 1
  fi
  local waited
  for waited in 1 2 3 4 5 6 7 8 9 10; do
    if ! gutpanel_port_busy; then
      break
    fi
    sleep 0.3
  done
  if gutpanel_port_busy; then
    gutpanel_die "Порт ${PORT} уже занят. Панель не запущена и чужой процесс не остановлен. Задайте свободный GUTPANEL_PORT."
  fi
  gutpanel_runtime_exports
  local uv_bin version
  uv_bin="$(command -v uv)"
  version="${VPSPANEL_VERSION:-}"
  if [[ "${PLATFORM}" == "macos" && "$(uname -s)" == "Darwin" ]]; then
    mkdir -p "${LAUNCH_AGENTS}"
    cat > "${PLIST_PATH}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>WorkingDirectory</key>
  <string>${APP_DIR}/mac-backend</string>
  <key>ProgramArguments</key>
  <array>
    <string>${uv_bin}</string>
    <string>run</string>
    <string>uvicorn</string>
    <string>app.main:app</string>
    <string>--host</string>
    <string>127.0.0.1</string>
    <string>--port</string>
    <string>${PORT}</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>VPSPANEL_PORT</key>
    <string>${PORT}</string>
    <key>VPSPANEL_VERSION</key>
    <string>${version}</string>
    <key>VPSPANEL_DB_PATH</key>
    <string>${DB_PATH}</string>
    <key>VPSPANEL_PROTECTED_HOSTS_PATH</key>
    <string>${HOSTS_PATH}</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOG_FILE}</string>
  <key>StandardErrorPath</key>
  <string>${LOG_FILE}</string>
</dict>
</plist>
EOF
    local uid
    uid="$(id -u)"
    launchctl bootstrap "gui/${uid}" "${PLIST_PATH}"
    launchctl kickstart -k "gui/${uid}/${LABEL}"
    return
  fi
  cat > "${SERVICE_DIR}/${UNIT_NAME}" <<EOF
[Unit]
Description=GutPanel
After=network.target

[Service]
WorkingDirectory=${APP_DIR}/mac-backend
ExecStart=${uv_bin} run uvicorn app.main:app --host 127.0.0.1 --port ${PORT}
Environment=VPSPANEL_PORT=${PORT}
Environment=VPSPANEL_VERSION=${version}
Environment=VPSPANEL_DB_PATH=${DB_PATH}
Environment=VPSPANEL_PROTECTED_HOSTS_PATH=${HOSTS_PATH}
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
  if [[ "$(uname -s)" == "Linux" && "$(id -u)" -eq 0 ]] && gutpanel_need_cmd systemctl; then
    cp "${SERVICE_DIR}/${UNIT_NAME}" "/etc/systemd/system/${UNIT_NAME}"
    systemctl daemon-reload
    systemctl enable --now "${UNIT_NAME}"
    echo 1 > "${SERVICE_DIR}/systemd.flag"
    return
  fi
  (
    cd "${APP_DIR}/mac-backend"
    VPSPANEL_PORT="${PORT}" \
      VPSPANEL_VERSION="${version}" \
      VPSPANEL_DB_PATH="${DB_PATH}" \
      VPSPANEL_PROTECTED_HOSTS_PATH="${HOSTS_PATH}" \
      nohup "${uv_bin}" run uvicorn app.main:app --host 127.0.0.1 --port "${PORT}" \
      > "${LOG_FILE}" 2>&1 &
    echo $! > "${PID_FILE}"
  )
}

gutpanel_wait_health() {
  local i
  for i in $(seq 1 40); do
    if curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

gutpanel_backup_state() {
  local dest="$1"
  mkdir -p "${dest}"
  chmod 700 "${dest}"
  python3 - "${DB_PATH}" "${dest}" "${HOSTS_PATH}" "${MARKER_PATH}" <<'PY'
import shutil
import sqlite3
import sys
from pathlib import Path

db, dest, hosts, marker = sys.argv[1:]
dest_path = Path(dest)
dest_path.mkdir(parents=True, exist_ok=True)
if Path(db).is_file():
    out = dest_path / "vpspanel.db"
    src = sqlite3.connect(db)
    dst = sqlite3.connect(out)
    src.backup(dst)
    dst.close()
    src.close()
    out.chmod(0o600)
for path in (hosts, marker):
    src = Path(path)
    if src.is_file():
        target = dest_path / src.name
        shutil.copy2(src, target)
        target.chmod(0o600)
PY
}

gutpanel_restore_backup() {
  local dest="$1"
  if [[ -f "${dest}/vpspanel.db" ]]; then
    cp "${dest}/vpspanel.db" "${DB_PATH}"
    chmod 600 "${DB_PATH}"
  fi
  if [[ -f "${dest}/protected-hosts.json" ]]; then
    cp "${dest}/protected-hosts.json" "${HOSTS_PATH}"
    chmod 600 "${HOSTS_PATH}"
  fi
  if [[ -f "${dest}/install.json" ]]; then
    cp "${dest}/install.json" "${MARKER_PATH}"
  fi
}

gutpanel_restore_interrupted() {
  [[ -f "${LOCK_FILE}" ]] || return 1
  gutpanel_say "Найдено прерванное обновление. Возвращаю предыдущие файлы и базу."
  python3 - "${LOCK_FILE}" "${APP_DIR}" "${DB_PATH}" "${HOSTS_PATH}" "${MARKER_PATH}" <<'PY'
import json
import shutil
import sys
from pathlib import Path

lock, app, db, hosts, marker = map(Path, sys.argv[1:])
data = json.loads(lock.read_text(encoding="utf-8"))
previous = Path(data["previous_app"])
backup = Path(data["backup"])
if previous.is_dir():
    if app.exists():
        shutil.rmtree(app)
    shutil.move(str(previous), str(app))
if (backup / "vpspanel.db").is_file():
    shutil.copy2(backup / "vpspanel.db", db)
if (backup / "protected-hosts.json").is_file():
    shutil.copy2(backup / "protected-hosts.json", hosts)
if (backup / "install.json").is_file():
    shutil.copy2(backup / "install.json", marker)
lock.unlink(missing_ok=True)
PY
  gutpanel_start_panel || true
  gutpanel_wait_health || true
}

gutpanel_migrate() {
  if [[ "${GUTPANEL_FAIL_MIGRATION:-}" == "1" ]]; then
    gutpanel_say "Проверка: миграция специально завершилась ошибкой."
    return 1
  fi
  python3 - "${STATE_DIR}/schema.json" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
path.write_text(json.dumps({"schema": 1}, ensure_ascii=False) + "\n", encoding="utf-8")
path.chmod(0o600)
PY
}

gutpanel_version_of() {
  local file="$1/VERSION"
  if [[ -f "${file}" ]]; then
    tr -d '[:space:]' < "${file}"
  else
    printf '%s\n' "0"
  fi
}

gutpanel_runtime_exports() {
  export VPSPANEL_PORT="${PORT}"
  export VPSPANEL_DB_PATH="${DB_PATH}"
  export VPSPANEL_PROTECTED_HOSTS_PATH="${HOSTS_PATH}"
  local version=""
  version="$(gutpanel_version_of "${APP_DIR}")"
  if [[ -n "${version}" && "${version}" != "0" ]]; then
    export VPSPANEL_VERSION="${version}"
  fi
}

gutpanel_print_access() {
  local login=""
  login="$(gutpanel_login_name)"
  gutpanel_say "Панель слушает только 127.0.0.1:${PORT}."
  gutpanel_say "На этом компьютере откройте http://127.0.0.1:${PORT}/"
  if [[ "${PLATFORM}" == "linux" ]]; then
    gutpanel_say "С другого компьютера, с проверкой ключа хоста:"
    gutpanel_say "ssh -L ${PORT}:127.0.0.1:${PORT} ${login}@$(hostname)"
  fi
}

gutpanel_servers_json() {
  curl -fsS "http://127.0.0.1:${PORT}/api/servers"
}

gutpanel_register_this_host() {
  local agent_port="${GUTPANEL_LOCAL_AGENT_PORT:-7777}"
  gutpanel_say "Будут использованы такие части:"
  gutpanel_say "- запись сервера в базе панели, алиас gutpanel-this-host, адрес 127.0.0.1;"
  gutpanel_say "- vps-agent на 127.0.0.1:${agent_port}, если его ещё нет."
  gutpanel_say "Ключи из ~/.ssh не копируются. Общий SSH config и known_hosts не меняются."
  if gutpanel_agent_install_allowed; then
    gutpanel_say "Запускаю vps-agent/install.sh."
    if ! bash "${APP_DIR}/vps-agent/install.sh"; then
      gutpanel_say "Агент не установился. Панель остаётся доступной."
      gutpanel_say "Повторить: снова выполните команду установки на VPS от root и ответьте «д»."
    fi
  else
    gutpanel_say "Контейнер vps-agent ответ «Да» ставит только от root на Linux ($(uname -s), uid $(id -u)). Сейчас контейнер не ставится. Запись сервера создаётся, связь проверяется."
  fi
  python3 - "${PORT}" "${agent_port}" <<'PY'
import json
import sys
import urllib.error
import urllib.request

port, agent_port = sys.argv[1], int(sys.argv[2])
base = f"http://127.0.0.1:{port}"

def call(method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read().decode()
        return resp.status, json.loads(body) if body else {}

try:
    status, servers = call("GET", "/api/servers")
except urllib.error.HTTPError as exc:
    print(f"Список серверов не прочитан: HTTP {exc.code}. Панель продолжает работать.")
    sys.exit(0)
existing = next((item for item in servers if item.get("ssh_alias") == "gutpanel-this-host"), None)
if existing:
    server_id = existing["id"]
    print(f"Запись уже есть, id {server_id}. Новая не создаётся.")
else:
    try:
        code, created = call(
            "POST",
            "/api/servers",
            {
                "name": "Этот VPS",
                "ssh_alias": "gutpanel-this-host",
                "host": "127.0.0.1",
                "agent_port": agent_port,
                "notes": "Добавлен установщиком на этом же хосте",
            },
        )
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        print(f"Запись сервера не создана: HTTP {exc.code}. Панель продолжает работать.")
        print(detail)
        print("Повторить: откройте панель и нажмите «Добавить сервер».")
        sys.exit(0)
    server_id = created["id"]
    print(f"Создана запись {server_id}.")
try:
    code, tunnel = call("POST", f"/api/servers/{server_id}/connect")
except urllib.error.HTTPError as exc:
    print(f"Подключение не выполнено: HTTP {exc.code}. Панель продолжает работать.")
    print("Повторить: откройте панель, сервер «Этот VPS», кнопка «Подключиться».")
    sys.exit(0)
state = tunnel.get("state")
healthy = tunnel.get("agent_healthy")
if state == "connected" and healthy:
    print("Статус: подключён. Агент ответил на проверку.")
else:
    detail = tunnel.get("last_error") or state or "нет ответа"
    print(f"Подключение не подтверждено: {detail}.")
    print("Панель продолжает работать. Повторить: кнопка «Подключиться» у сервера «Этот VPS».")
PY
}

gutpanel_ask_local_vps() {
  if [[ -f "${MARKER_PATH}" ]]; then
    gutpanel_say "Выбор про этот VPS уже сохранён, вопрос повторно не задаётся."
    return
  fi
  gutpanel_say "Панель установлена. Добавить этот VPS в панель как управляемый сервер? [д/Н]"
  local reply=""
  if ! reply="$(gutpanel_read_tty)"; then
    reply=""
  fi
  mkdir -p "${STATE_DIR}"
  if gutpanel_is_yes "${reply}"; then
    gutpanel_register_this_host || true
    python3 - "${MARKER_PATH}" <<'PY'
import json, sys
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps({"asked_local_vps": True, "added_local_vps": True}) + "\n", encoding="utf-8")
PY
  else
    gutpanel_say "Сервер не добавлен. Список пуст."
    gutpanel_say "Позже: в панели «Обзор» → «Добавить сервер», поля «SSH-алиас», «Название в панели» и «Публичный IPv4»."
    python3 - "${MARKER_PATH}" <<'PY'
import json, sys
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps({"asked_local_vps": True, "added_local_vps": False}) + "\n", encoding="utf-8")
PY
  fi
}

gutpanel_install() {
  gutpanel_prepare_paths
  local src
  src="$(gutpanel_source_dir)"
  [[ -f "${src}/VERSION" ]] || gutpanel_die "В источнике ${src} нет VERSION."
  local fresh=0
  if [[ ! -f "${DB_PATH}" && ! -f "${MARKER_PATH}" ]]; then
    fresh=1
  fi
  gutpanel_ensure_tools
  mkdir -p "${HOME_DIR}" "${STATE_DIR}" "${BACKUP_DIR}" "${SERVICE_DIR}"
  gutpanel_stop_panel
  gutpanel_write_hosts_if_missing
  gutpanel_copy_tree "${src}" "${APP_DIR}"
  gutpanel_build
  gutpanel_migrate
  gutpanel_start_panel
  gutpanel_wait_health || gutpanel_die "Панель не ответила на http://127.0.0.1:${PORT}/api/health. Лог: ${LOG_FILE}"
  local version
  version="$(gutpanel_version_of "${APP_DIR}")"
  gutpanel_say "Панель версии ${version} отвечает на проверку."
  if [[ "${PLATFORM}" == "linux" && "${fresh}" -eq 1 ]]; then
    gutpanel_ask_local_vps
  elif [[ "${PLATFORM}" == "linux" ]]; then
    gutpanel_say "Повторный запуск использует прежние записи. Вопрос про этот VPS не задаётся."
  fi
  gutpanel_print_access
}

gutpanel_update() {
  gutpanel_prepare_paths
  local src
  src="$(gutpanel_source_dir)"
  [[ -f "${src}/VERSION" ]] || gutpanel_die "В источнике ${src} нет VERSION."
  if [[ -f "${LOCK_FILE}" ]]; then
    gutpanel_restore_interrupted || gutpanel_die "Не удалось восстановить прерванное обновление."
  fi
  [[ -d "${APP_DIR}" ]] || gutpanel_die "Панель не установлена в ${HOME_DIR}. Сначала выполните установку."
  local current target
  current="$(gutpanel_version_of "${APP_DIR}")"
  target="$(gutpanel_version_of "${src}")"
  if [[ "${current}" == "${target}" ]]; then
    gutpanel_say "Уже установлена версия ${current}. Состояние не изменялось."
    gutpanel_start_panel
    gutpanel_wait_health || gutpanel_die "Текущая панель не ответила на проверку."
    gutpanel_print_access
    return
  fi
  gutpanel_ensure_tools
  local stamp backup previous
  stamp="$(date +%Y%m%d%H%M%S)"
  backup="${BACKUP_DIR}/${stamp}"
  previous="${HOME_DIR}/app.previous"
  gutpanel_stop_panel
  gutpanel_backup_state "${backup}"
  rm -rf "${previous}"
  mv "${APP_DIR}" "${previous}"
  python3 - "${LOCK_FILE}" "${previous}" "${backup}" "${current}" <<'PY'
import json, sys
from pathlib import Path
path, previous, backup, current = sys.argv[1:]
Path(path).write_text(json.dumps({
    "previous_app": previous,
    "backup": backup,
    "version": current,
}) + "\n", encoding="utf-8")
PY
  if [[ "${GUTPANEL_FAIL_AFTER_BACKUP:-}" == "1" ]]; then
    gutpanel_say "Проверка: обновление прервано после резервной копии."
    exit 1
  fi
  if ! gutpanel_copy_tree "${src}" "${APP_DIR}"; then
    gutpanel_say "Копирование не удалось, возвращаю предыдущую версию."
    rm -rf "${APP_DIR}"
    mv "${previous}" "${APP_DIR}"
    gutpanel_restore_backup "${backup}"
    rm -f "${LOCK_FILE}"
    gutpanel_start_panel || true
    exit 1
  fi
  if ! gutpanel_build || ! gutpanel_migrate; then
    gutpanel_say "Сборка или миграция не удалась, возвращаю предыдущую версию и базу."
    rm -rf "${APP_DIR}"
    mv "${previous}" "${APP_DIR}"
    gutpanel_restore_backup "${backup}"
    rm -f "${LOCK_FILE}"
    gutpanel_start_panel
    gutpanel_wait_health || true
    exit 1
  fi
  if ! gutpanel_start_panel || ! gutpanel_wait_health; then
    gutpanel_say "Новая версия не прошла проверку, возвращаю предыдущую версию и базу."
    gutpanel_stop_panel
    rm -rf "${APP_DIR}"
    mv "${previous}" "${APP_DIR}"
    gutpanel_restore_backup "${backup}"
    rm -f "${LOCK_FILE}"
    gutpanel_start_panel
    gutpanel_wait_health || true
    exit 1
  fi
  rm -rf "${previous}"
  rm -f "${LOCK_FILE}"
  gutpanel_say "Обновление завершено: ${current} → ${target}. Записи серверов сохранены."
  gutpanel_print_access
}

gutpanel_uninstall() {
  gutpanel_prepare_paths
  if [[ ! -d "${APP_DIR}" && ! -f "${DB_PATH}" && ! -f "${MARKER_PATH}" && ! -f "${HOSTS_PATH}" ]]; then
    gutpanel_say "Панель не установлена. Удалять нечего, сохранённые данные не найдены."
    exit 0
  fi
  gutpanel_say "1) Удалить приложение и сохранить данные [по умолчанию, Enter]"
  gutpanel_say "2) Удалить приложение вместе с его данными"
  local reply=""
  if ! reply="$(gutpanel_read_tty)"; then
    gutpanel_say "Нет терминала. Удаление не выполнено, данные не изменены."
    exit 0
  fi
  if [[ -z "${reply}" || "${reply}" == "1" ]]; then
    gutpanel_stop_panel
    rm -rf "${APP_DIR}" "${HOME_DIR}/app.previous" "${HOME_DIR}/app.failed"
    gutpanel_say "Приложение остановлено, автозапуск ${LABEL} выключен, файлы приложения удалены."
    gutpanel_say "Данные сохранены в ${STATE_DIR}."
    gutpanel_say "Повторная установка подхватит эту базу и список серверов."
    if [[ "${PLATFORM}" == "linux" ]]; then
      gutpanel_say "Локальный vps-agent, если он установлен отдельно, не удалялся."
    fi
    return
  fi
  if [[ "${reply}" != "2" ]]; then
    gutpanel_say "Неизвестный ответ. Удаление не выполнено."
    exit 0
  fi
  gutpanel_say "Будут удалены только эти пути установки:"
  gutpanel_say "- ${APP_DIR}"
  gutpanel_say "- ${HOME_DIR}/app.previous"
  gutpanel_say "- ${STATE_DIR} (база, protected-hosts.json, отметка установки)"
  gutpanel_say "- ${BACKUP_DIR} (копии, созданные обновлением этой установки)"
  gutpanel_say "- ${PLIST_PATH} или ${SERVICE_DIR}/${UNIT_NAME}"
  gutpanel_say "Чужие файлы, экспорты вне этого каталога и отдельно установленный vps-agent не входят в список."
  gutpanel_say "Для подтверждения введите слово: удалить"
  local confirm=""
  if ! confirm="$(gutpanel_read_tty)"; then
    gutpanel_say "Нет терминала. Полное удаление не выполнено."
    exit 0
  fi
  if [[ "${confirm}" != "удалить" ]]; then
    gutpanel_say "Полное удаление отменено. Ничего не изменено."
    exit 0
  fi
  gutpanel_stop_panel
  rm -rf "${APP_DIR}" "${HOME_DIR}/app.previous" "${HOME_DIR}/app.failed" "${STATE_DIR}" "${BACKUP_DIR}" "${SERVICE_DIR}"
  gutpanel_say "Приложение и данные этой установки удалены."
  gutpanel_say "Отдельно установленный vps-agent не удалялся."
  gutpanel_say "Следующая установка начнётся с пустым списком серверов."
}
