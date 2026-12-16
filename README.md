# GutPanel

[English](README.en.md)

Панель для своих VPS: SSH, наблюдение, бэкапы и доступы клиентов. Доступна только с этого компьютера. Лицензия MIT.

![Обзор](docs/screens/overview.png)

## Быстрый старт

macOS, в Терминале:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/install-macos.sh" -o "$script" && bash < "$script"
)
```

Linux, в SSH-сессии:

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/install-vps.sh" -o "$script" && bash < "$script"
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
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/update-macos.sh" -o "$script" && bash < "$script"
)
```

Обновить на Linux. Настройки и добавленные серверы сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/update-vps.sh" -o "$script" && bash < "$script"
)
```

Удалить с macOS. По умолчанию, в том числе Enter, данные сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/uninstall-macos.sh" -o "$script" && bash < "$script"
)
```

Удалить с Linux. По умолчанию, в том числе Enter, данные сохраняются.

```bash
(
  script="$(mktemp "${TMPDIR:-/tmp}/gutpanel.XXXXXX")" || exit
  trap 'rm -f -- "$script"' EXIT
  curl -fsSL "https://github.com/igorkomladze-alt/panel_gut/raw/refs/tags/v0.4.4-a/scripts/uninstall-vps.sh" -o "$script" && bash < "$script"
)
```

</details>

<details>
<summary>Ещё экраны</summary>

![Маршрутизация](docs/screens/routing.png)

![Инструменты и бэкапы](docs/screens/tools.png)

![Диагностика](docs/screens/diagnostics.png)

</details>
