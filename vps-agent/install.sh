#!/usr/bin/env bash
set -euo pipefail

# Idempotent installer / updater for vps-agent on Ubuntu 22.04 / 24.04 (KVM).
# Security invariant: agent listens strictly on 127.0.0.1:7777.

APP_DIR="/opt/vpspanel"
DATA_DIR="${APP_DIR}/data"
CONFIG_DIR="${APP_DIR}/config"
BACKUPS_DIR="${APP_DIR}/backups"
CONTAINER_NAME="vpspanel-agent"
IMAGE_NAME="vpspanel-agent:latest"
ROLLBACK_IMAGE="vpspanel-agent:rollback"
AGENT_PORT="${VPSAGENT_PORT:-7777}"
HEALTH_URL="http://127.0.0.1:${AGENT_PORT}/api/health"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() {
    printf '[vpspanel-install] %s\n' "$*"
}

die() {
    printf '[vpspanel-install] ERROR: %s\n' "$*" >&2
    exit 1
}

require_root() {
    if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
        die "Запустите install.sh от root (sudo ./install.sh)"
    fi
}

check_environment() {
    local os_release="${VPSPANEL_OS_RELEASE_FILE:-/etc/os-release}"
    if [[ -r "${os_release}" ]]; then
        # shellcheck disable=SC1090
        source "${os_release}"
    fi
    local version="${VERSION_ID:-}"
    if [[ "${ID:-}" != "ubuntu" || ( "${version}" != "22.04" && "${version}" != "24.04" ) ]]; then
        if [[ "${VPSPANEL_ALLOW_UNSUPPORTED_OS:-}" == "1" ]]; then
            log "WARNING: ОС '${PRETTY_NAME:-unknown}' не входит в Ubuntu 22.04/24.04"
        else
            die "Поддерживаются только Ubuntu 22.04 и 24.04 (сейчас: ${PRETTY_NAME:-не прочитано}). Для исключения: VPSPANEL_ALLOW_UNSUPPORTED_OS=1"
        fi
    fi

    if command -v systemd-detect-virt >/dev/null 2>&1; then
        local virt
        virt="$(systemd-detect-virt || true)"
        if [[ "${virt}" == "openvz" || "${virt}" == "lxc" ]]; then
            die "Виртуализация '${virt}' не поддерживается. Требуется KVM."
        fi
        log "Виртуализация: ${virt:-bare-metal}"
    fi

    local avail_mb
    avail_mb="$(df -Pm / | awk 'NR==2 {print $4}')"
    # 2048 MB хватает на образ, копию отката и данные. Занятые 80/443/7777
    # не считаем ошибкой: при обновлении их уже держит стек панели.
    if [[ "${avail_mb:-0}" -lt 2048 ]]; then
        die "Недостаточно свободного места на / (${avail_mb} MB < 2048 MB) для образа, отката и данных"
    fi
    log "Свободно на /: ${avail_mb} MB"
}

ensure_docker() {
    if command -v docker >/dev/null 2>&1; then
        log "Docker уже установлен: $(docker --version)"
    else
        log "Устанавливаю Docker Engine..."
        apt-get update -y
        apt-get install -y ca-certificates curl gnupg
        install -m 0755 -d /etc/apt/keyrings
        curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
        chmod a+r /etc/apt/keyrings/docker.gpg
        # shellcheck disable=SC1091
        source /etc/os-release
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
            > /etc/apt/sources.list.d/docker.list
        apt-get update -y
        apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    fi
    systemctl enable --now docker
}

prepare_dirs() {
    install -d -m 0700 "${APP_DIR}" "${DATA_DIR}" "${CONFIG_DIR}" "${BACKUPS_DIR}"
    install -d -m 0700 "${DATA_DIR}/gateway" "${DATA_DIR}/xray" "${DATA_DIR}/hysteria2"
    local token_file="${DATA_DIR}/.agent_token"
    if [[ ! -s "${token_file}" ]]; then
        (
            umask 077
            if command -v openssl >/dev/null 2>&1; then
                openssl rand -hex 32 > "${token_file}"
            else
                od -An -N32 -tx1 /dev/urandom | tr -d ' \n' > "${token_file}"
                printf '\n' >> "${token_file}"
            fi
        )
        chmod 0600 "${token_file}"
        log "Сгенерирован токен доступа агента: ${token_file} (0600)"
    else
        chmod 0600 "${token_file}"
    fi
}

start_container() {
    local image="$1"
    docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
    docker run -d \
        --name "${CONTAINER_NAME}" \
        --restart unless-stopped \
        --network host \
        --cap-add NET_ADMIN \
        -v "${DATA_DIR}:/data" \
        -v /var/run/docker.sock:/var/run/docker.sock \
        -e VPSAGENT_DATA_DIR=/data \
        -e VPSAGENT_HOST_DATA_DIR="${DATA_DIR}" \
        -e VPSAGENT_API_TOKEN_FILE=/data/.agent_token \
        -e VPSAGENT_PORT="${AGENT_PORT}" \
        "${image}" \
        sh -c 'if [ -f /app/app/serve.py ]; then exec python -m app.serve; fi
               exec uvicorn app.main:app --host 127.0.0.1 --port "$VPSAGENT_PORT"' >/dev/null
}

wait_for_health() {
    local attempts=30
    local i
    for ((i = 1; i <= attempts; i++)); do
        if curl -fsS --max-time 2 "${HEALTH_URL}" >/dev/null 2>&1; then
            log "Healthcheck OK: ${HEALTH_URL}"
            return 0
        fi
        sleep 1
    done
    return 1
}

deploy_with_rollback() {
    local had_previous=0
    local running_image=""
    if [[ "$(docker inspect -f '{{.State.Running}}' "${CONTAINER_NAME}" 2>/dev/null || true)" == "true" ]]; then
        running_image="$(docker inspect -f '{{.Image}}' "${CONTAINER_NAME}" 2>/dev/null || true)"
    fi

    if [[ -n "${running_image}" ]]; then
        log "Сохраняю образ работающего контейнера в ${ROLLBACK_IMAGE} для отката..."
        docker tag "${running_image}" "${ROLLBACK_IMAGE}"
        had_previous=1
    elif docker image inspect "${ROLLBACK_IMAGE}" >/dev/null 2>&1; then
        log "Сохраняю существующий проверенный образ ${ROLLBACK_IMAGE} (текущий контейнер не запущен)..."
        had_previous=1
    elif docker image inspect "${IMAGE_NAME}" >/dev/null 2>&1; then
        log "Сохраняю текущий образ в ${ROLLBACK_IMAGE} для отката..."
        docker tag "${IMAGE_NAME}" "${ROLLBACK_IMAGE}"
        had_previous=1
    fi

    log "Собираю образ ${IMAGE_NAME} из ${SCRIPT_DIR}..."
    docker build -t "${IMAGE_NAME}" "${SCRIPT_DIR}"

    log "Запускаю контейнер ${CONTAINER_NAME} на 127.0.0.1:${AGENT_PORT}..."
    if start_container "${IMAGE_NAME}"; then
        if wait_for_health; then
            log "vps-agent успешно запущен и отвечает на 127.0.0.1:${AGENT_PORT}"
            return 0
        fi
        log "WARNING: новый контейнер не прошёл healthcheck! Последние логи:"
        docker logs --tail 40 "${CONTAINER_NAME}" || true
    else
        log "WARNING: Docker не смог запустить новый контейнер ${CONTAINER_NAME}!"
    fi

    if [[ "${had_previous}" -eq 1 ]]; then
        log "Выполняю автооткат на ${ROLLBACK_IMAGE}..."
        if start_container "${ROLLBACK_IMAGE}" && wait_for_health; then
            die "Обновление отклонено; выполнен успешный откат на предыдущую версию."
        fi
        docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
        die "Откат на ${ROLLBACK_IMAGE} также не прошёл healthcheck."
    fi

    docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
    die "Первый запуск vps-agent не удался."
}

main() {
    require_root
    check_environment
    ensure_docker
    prepare_dirs
    deploy_with_rollback
}

main "$@"
