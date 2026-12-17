# GutPanel

[English](README.en.md)

Локальная панель для своих VPS: SSH-туннели, живая телеметрия флота, доступы и мультиподписки, каскады с авторезервом, маршрутизация и бэкапы. Панель работает только локально и не открывает админку в интернет. Лицензия MIT.

![Сводка флота](docs/screens/overview.png)

## Возможности

- **Без публичной админки:** бэкенд слушает `127.0.0.1`, а агент на каждом VPS — только `127.0.0.1:7777` через SSH-туннель (или Unix-сокет, если панель и агент на одном сервере).
- **Сводка и инспектор узла:** живая телеметрия всех серверов по SSE, статус сервисов, пинги и выезжающий правый инспектор для быстрого перезапуска и проверки узла.
- **Протоколы и маскировка:** VLESS (REALITY TCP Vision и XHTTP), Hysteria2, AmneziaWG, self-steal, сайт-заглушка, TCP BBR и автовыпуск Let's Encrypt.
- **Клиенты и мультиподписки:** общий каталог клиентов, единый домен подписок, выборочное включение серверов и каскадов, лимиты трафика/срока и самодостаточная веб-страница подписки с QR и инструкциями для приложений.
- **Каскады и auto-failover:** несколько независимых цепочек на одном входном сервере поверх VLESS REALITY Vision, маршрутизация по категориям и автоматическое переключение на резерв при сбое.
- **Эксплуатация:** правила маршрутизации для Happ и Keenetic XKeen, бэкапы `/opt/vpspanel/data` на Mac/сервер, диагностика, фоновый Watchdog и опциональный Telegram-бот.

## Быстрый старт

macOS, в Терминале:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/install-macos.sh" -o "$script" && bash < "$script"
)
```

Linux, в SSH-сессии:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/install-vps.sh" -o "$script" && bash < "$script"
)
```

После установки на Linux откройте панель через SSH-проброс, который покажет установщик.
В окне входа введите логин `gutpanel` и пароль из файла `state/panel-password` на VPS.
Установщик покажет полный путь к файлу. Пароль сохраняется при обновлении.

### Требования панели

Python 3.12, Node.js, npm и uv. Одинаково на macOS и Linux. У панели нет требования Ubuntu и нет требования KVM. Если пакета нет, установщик называет только его и спрашивает, ставить ли. Порты 80 и 443 панели не нужны.

### Требования агента

Ubuntu 22.04 или 24.04 и KVM.

Если панель и агент работают на одном VPS, запись «Этот VPS» подключается через Unix-сокет.
После обновления панели со старого выпуска обновите и местный агент, запустив
`app/vps-agent/install.sh` из каталога установки панели от root.

<details>
<summary>Обновление и удаление</summary>

Команды загружают код из тега указанного релиза. Если обновление прервалось, повторите ту же команду.
Установщик восстановит предыдущую версию и данные перед новой попыткой.

Обновить на macOS. Настройки и добавленные серверы сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/update-macos.sh" -o "$script" && bash < "$script"
)
```

Обновить на Linux. Настройки и добавленные серверы сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/update-vps.sh" -o "$script" && bash < "$script"
)
```

Удалить с macOS. По умолчанию, в том числе Enter, данные сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/uninstall-macos.sh" -o "$script" && bash < "$script"
)
```

Удалить с Linux. По умолчанию, в том числе Enter, данные сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.5/scripts/uninstall-vps.sh" -o "$script" && bash < "$script"
)
```

</details>

<details>
<summary>Ещё экраны</summary>

#### Инспектор узла
![Инспектор узла](docs/screens/inspector.png)

#### Клиенты и мультиподписка
![Клиенты и доступы](docs/screens/accesses.png)

#### Веб-страница подписки
![Веб-страница подписки](docs/screens/subpage.png)

#### Каскад (цепочки серверов)
![Каскад](docs/screens/cascade.png)

#### Маршрутизация и Keenetic XKeen
![Маршрутизация](docs/screens/routing.png)

#### Диагностика флота
![Диагностика](docs/screens/diagnostics.png)

#### Инструменты и бэкапы
![Инструменты и бэкапы](docs/screens/tools.png)

</details>
