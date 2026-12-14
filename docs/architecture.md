# GutPanel (VPSPanel) — техническая спецификация

Личный автономный оркестратор VPS под **always-on macOS**: управление VPN/прокси-стеком на собственных VPS без публичной веб-админки, с обходом РКН/ТСПУ, контролем сроков и лимитов, мониторингом клиентов, Split Tunneling, экспортом под **Keenetic / XKeen** и встроенным Telegram-ботом `vpn-bot`.

> [!IMPORTANT]
> Панель не содержит чужих адресов. Модуль `mac-backend/app/ssh/safety.py` читает локальный файл `protected-hosts.json` рядом с базой и отклоняет перечисленные в нём IP, домены и SSH-алиасы. По умолчанию отсутствующий файл означает пустой список. Для установки с обязательной защитой задайте абсолютный путь в `VPSPANEL_PROTECTED_HOSTS_PATH` и включите `VPSPANEL_REQUIRE_PROTECTED_HOSTS=true`. Если файл отсутствует, не читается или все списки пусты, запуск остановится до открытия базы. Состав списков проверяет владелец. Дополнительные маршруты SNI берутся только из host-local `gateway/extra_sni.json`; без этого файла маршрутов нет.


Если сводная диагностика агента завершается ошибкой, панель один раз запрашивает метрики с таймаутом 5 секунд. Ответ с метриками переводит неполную диагностику в предупреждение. При ответе 404 от старого агента панель запрашивает компоненты отдельно и сохраняет успешные ответы. Сбой запроса метрик и подтверждённые критические ошибки по-прежнему вызывают тревогу.

---

## 1. Архитектура (Always-on Mac Control Plane + Push-подписки на VPS)

```mermaid
flowchart LR
    subgraph Mac["macOS (всегда включён, 127.0.0.1)"]
        UI["React 19 + Vite 6 + Tailwind UI"]
        CP["Mac Control Plane (FastAPI :8797)"]
        DB["SQLite (VPS, клиенты, лимиты, сроки, трафик, каскады)"]
        Poll["Фоновый поллер статистики + независимый Watchdog"]
        BotAPI["Bot Integration API (/api/bot/v1)"]
        BotProxy["Bot API Loopback Proxy (только /api/bot/v1/*)"]
        SSH["SSH Tunnel Manager (~/.ssh + safety guard)"]
        UI <--> CP
        CP <--> DB
        Poll <--> DB
        BotAPI <--> DB
        BotProxy --> BotAPI
        CP <--> SSH
        Poll <--> SSH
    end

    subgraph VPS["VPS (Ubuntu 22.04/24.04, KVM, Docker)"]
        Agent["vps-agent (FastAPI :7777, только 127.0.0.1)"]
        GW["Gateway: HAProxy :443 + NGINX заглушка + /sub/<token> + Certbot"]
        Xray["Xray-core (VLESS+REALITY XHTTP/Vision + Stats API + HTTPS Proxy)"]
        Hy2["Hysteria2 (UDP/QUIC + Salamander + Port Hopping + Traffic API)"]
        AWG["AmneziaWG (1.5 / 3.1, блокировка приватных сетей)"]
        WARP["Cloudflare WARP (127.0.0.1:40000)"]
        AdG["AdGuard Home DNS (127.0.0.1:5353)"]
        BotVPS["vpn-bot (опц., Docker --network host)"]
        Agent --> GW
        Agent --> Xray
        Agent --> Hy2
        Agent --> AWG
        Agent --> WARP
        Agent --> AdG
    end

    SSH == "SSH local port-forward (-L)" ==> Agent
    BotVPS -. "SSH reverse forward (-R :18797)" .-> BotProxy
    Clients["Happ / Hiddify / Amnezia / Keenetic XKeen"] -. "HTTPS /sub/<token> + VPN" .-> GW
```

### Ключевые принципы безопасности и эксплуатации
- **Нет публичной админки:** `mac-backend` (`127.0.0.1:8797`) и `vps-agent` (`127.0.0.1:7777`) недоступны из интернета; связь Mac ↔ VPS идёт через SSH local port-forward.
- **Кодовая изоляция боевых серверов:** `app/ssh/safety.py` блокирует операции к защищённым IP/доменам/алиасам на уровне API, парсера `~/.ssh/config`, `tunnel.py`, `bootstrap.py` и `bot_api/manager.py`.
- **Ключи остаются на Mac:** используется системный `~/.ssh/config` и `ssh-agent`; проверка host key не отключается (`StrictHostKeyChecking=no` запрещён).
- **Узкий обратный туннель бота:** в режиме «бот на VPS» обратный туннель `-R 127.0.0.1:18797` ведёт не на порт панели, а на `BotApiLoopbackProxy`, который пропускает только нормализованные запросы `/api/bot/v1/*` и отклоняет остальные с `403`.
- **Автообновляемые HTTPS-подписки 24/7:** `mac-backend` пушит готовый snapshot подписки на `Gateway NGINX` (`https://<domain>/sub/<sub_token>`) с заголовками `Subscription-Userinfo`, `Profile-Update-Interval`, `Profile-Title` (с поддержкой кириллицы через `base64:`), `routing` (`happ://routing/onadd/...`) и `hwid-limit`. Во время массовой публикации конфиг агента кэшируется (`stack_cache`), а заглушки `PENDING_…` отфильтровываются.
- **Стабильные подписочные ссылки:** `sub_token` клиента не меняется при продлении срока, сбросе трафика, смене ключей REALITY или добавлении/замене VPS.
- **Восстановимость:** состояние на VPS хранится в `/opt/vpspanel/data` (`0700`); `install.sh` сохраняет `vpspanel-agent:rollback`, проверяет `/api/health` и откатывается при сбое. Бэкапы `/opt/vpspanel/data` разыменовывают внутренние симлинки Let's Encrypt и исключают `.agent_token`, `adguard/work`, `letsencrypt/accounts`. Для SQLite БД панели предусмотрен `scripts/backup-panel-db.sh`.

---

## 2. Обход РКН / ТСПУ и VPN-стек

- **Мультипротокольность в каждой подписке:**
  1. **VLESS + REALITY + XHTTP** — основной TCP-транспорт (плюс режим Self-Steal поверх собственного домена и TLS Let's Encrypt);
  2. **VLESS + REALITY + TCP (`xtls-rprx-vision`)** — резервный профиль;
  3. **Hysteria2 (UDP/QUIC + Salamander + UDP Port Hopping)** — случайный UDP-порт (`30000–55000`), без выдачи `insecure=1` без явного `pinSHA256`;
  4. **AmneziaWG (версии `1.5` и `3.1`)** — обфускация заголовков и junk-пакеты, автоматическая блокировка приватных/metadata/Docker-подсетей на `awg0`;
  5. **Каскад (Входной VPS → Выходной VPS + резервный выход)** — межузловой туннель VLESS+REALITY/XHTTP на выделенном служебном `cascade_bridge_uuid` (`__cascade_bridge__@vpspanel.local`), не зависящем от статуса и квот реальных клиентов.
- **Гигиена маскировки:** встроенный сканер доступных TLS 1.3 SNI, `uTLS` fingerprint (`firefox`/`chrome`/`safari`), ротация `ShortId` и `x25519` без смены `sub_token`, правдоподобная заглушка `NGINX + Certbot` на `HAProxy :443`, опциональный HTTPS-прокси (`:18443`), Cloudflare WARP per-client и AdGuard Home DNS.

---

## 3. Split Tunneling, списки сайтов и экспорт под Keenetic / XKeen

- **Два режима маршрутизации:**
  - **`only_selected_via_vpn`** — через VPN идут только выбранные категории и пользовательские домены (рекомендуется для **Keenetic + XKeen**).
  - **`all_except_direct`** — весь трафик через VPN, кроме РФ (`.ru/.su/.рф`, `geoip:ru`, `geoip:private`, банки, Госуслуги) и исключений.
- **Экспорт под роутеры и приложения:**
  - **Keenetic + XKeen (Xray):** `04_outbounds.json` + `05_routing.json` и загрузка по SSH с белым списком путей.
  - **Keenetic + XKeen (Mihomo / Clash Meta):** YAML-профиль с `vless` REALITY + `hysteria2` и `url-test` по мультисерверным узлам.
  - **Keenetic (нативно):** `.conf` и QR для `AmneziaWG`.
  - **Happ / Hiddify:** URI, автообновляемая HTTPS-ссылка, QR и routing-профиль.

---

## 4. Клиенты, лимиты, Watchdog и `vpn-bot`

- **Модель клиента (SQLite на Mac):** `id`, `name`, `tg_id`, `sub_token`, `vless_uuid`, `hysteria2_password`, `enabled`, `status` (`active` / `disabled` / `expired` / `quota_exceeded`), `expires_at`, `traffic_limit_bytes`, `traffic_up_bytes`, `traffic_down_bytes`, `traffic_reset_epoch`, `max_devices`, `use_warp`, `enabled_protocols`, `multi_server_enabled`, `server_protocols`, `last_seen_at`, `online`, `payment_note`, `notes`.
- **Управление в панели и боте:** продление `+30 / +90 / +365 / ∞`, сброс счётчика трафика (с автоматическим сбросом при продлении `quota_exceeded`), смена лимита ГБ, сохранение пользовательских заметок, матрица протоколов по серверам.
- **Поллер и Watchdog:** поллер снимает трафик/онлайн и пишет замеры в `client_usage_samples` (с индексами по `sampled_at` и `(client_id, sampled_at)`); `WatchdogService` работает независимо от интервала поллера, автоподключает туннели, лечит обрывы, логирует ошибки и шлёт алерты (macOS / Telegram).
- **Bot Integration API (`/api/bot/v1/*`, fail-closed):**
  - `GET /api/bot/v1/health`, `GET /api/bot/v1/users`, `GET /api/bot/v1/users/expiring`
  - `GET /api/bot/v1/users/by-tg/{tg_id}`, `GET /api/bot/v1/users/by-tg/{tg_id}/servers`
  - `POST /api/bot/v1/users`, `GET/PATCH/DELETE /api/bot/v1/users/{client_id}` (`409` при конфликте имени)
  - `POST /api/bot/v1/users/{client_id}/renew` (продление, `reset_traffic`, `traffic_limit_gb`, `set_unlimited_time`)
- **Telegram-бот (`vpn-bot`):** `aiogram 3` (long polling), два режима запуска из UI — локально на Mac или в Docker на VPS через узкий обратный туннель; кулдаун заявок (5 минут) от флуда.

---

## 5. Структура репозитория

```text
VPSPanel/
├── README.md
├── AGENTS.md
├── docs/
│   └── architecture.md
├── mac-backend/              # FastAPI + SQLite + SSH Tunnel Manager + Watchdog + Bot API
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── fleet.py
│   │   ├── monitor.py
│   │   ├── watchdog.py
│   │   ├── bot_api/          # router.py (/api/bot/v1), manager.py (local/VPS), bot_proxy.py
│   │   ├── db/               # database.py, models.py, repository.py
│   │   ├── proxy/            # проксирование запросов в vps-agent
│   │   ├── routing/          # Split Tunneling, каскады (cascade_builder.py), XKeen/Mihomo/Happ
│   │   ├── ssh/              # config_parser.py, safety.py, tunnel.py, bootstrap.py, keenetic.py
│   │   └── subscriptions/    # generator.py (VLESS XHTTP/Vision, Hysteria2, multi-server)
│   └── tests/
├── mac-frontend/             # React 19 + Vite 6 + Tailwind 4 (системные шрифты, ConfirmDialog)
│   └── src/
│       ├── pages/            # Dashboard, Accesses, Routing, Cascade, Diagnostics, Backups
│       └── components/       # UI-примитивы, модалки, QrModal, BootstrapServerModal
├── vps-agent/                # Docker-контейнер на VPS (Python 3.12 Alpine + FastAPI)
│   ├── Dockerfile
│   ├── install.sh            # идемпотентная установка / обновление с rollback
│   ├── app/
│   │   ├── main.py
│   │   ├── state.py
│   │   ├── runtime.py
│   │   ├── stats.py
│   │   ├── tools.py          # бэкапы (dereference LE symlinks), BBR, SNI-сканер
│   │   ├── drivers/          # gateway, xray, hysteria2, amneziawg, warp, adguard
│   │   └── doctor/           # проверки состояния хоста и стека
│   └── tests/
├── vpn-bot/                  # Telegram-бот (aiogram 3)
│   ├── Dockerfile
│   ├── bot/                  # main.py, handlers.py, keyboards.py, panel_client.py, texts.py
│   └── tests/
└── scripts/
    ├── dev.sh                # разработка с изолированной БД (mac-backend/data/dev/vpspanel-dev.db)
    ├── install-launchd.sh    # автозапуск на macOS (local.vpspanel.agent)
    └── backup-panel-db.sh    # горячий бэкап SQLite БД панели
```

---

## 6. Статус этапов реализации

- **Этап 1 (реализован):** каркас `mac-backend`/`mac-frontend`/`vps-agent`, HAProxy + NGINX + Certbot + `/sub/<token>`, Xray REALITY (XHTTP + Vision + Stats API), Hysteria2 (Salamander + Port Hopping), Split Tunneling, экспорт Happ/Hiddify/Mihomo/Keenetic XKeen, `/api/bot/v1`.
- **Этап 2 (реализован):** AmneziaWG (`1.5`/`3.1`, блокировка приватных сетей), Cloudflare WARP per-client, AdGuard Home DNS, сканер SNI, BBR, поллер статистики, Watchdog, бэкап/восстановление `/opt/vpspanel/data` (включая сертификаты Let's Encrypt) и бэкап БД панели.
- **Этап 3 (реализован):** мультисерверные подписки с матрицей протоколов, каскады (Entry → Exit + failover на служебном `cascade_bridge_uuid`), Doctor auto-fix, hardening (с проверкой открытого туннеля и фактических UDP-портов), смена SSH-порта с автооткатом, встроенный Telegram-бот `vpn-bot` (Mac и VPS-режим с узким reverse-proxy).
- **Этап 4 (частично):** реализован автозапуск `mac-backend` на macOS через `launchd` (`scripts/install-launchd.sh`); опциональное обёртывание в `Tauri .app` оставлено на будущее.
