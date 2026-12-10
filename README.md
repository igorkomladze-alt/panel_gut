# GutPanel

[English](README.en.md)

Панель для своих VPS: SSH, наблюдение, бэкапы и доступы клиентов. Доступна только с этого компьютера. Лицензия MIT.

![Обзор](docs/screens/overview.png)

## Быстрый старт

macOS, в Терминале:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.0/scripts/install-macos.sh | bash
```

Linux, в SSH-сессии:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.0/scripts/install-vps.sh | bash
```

### Требования панели

Python 3.12, Node.js, npm и uv. Одинаково на macOS и Linux. У панели нет требования Ubuntu и нет требования KVM. Если пакета нет, установщик называет только его и спрашивает, ставить ли. Порты 80 и 443 панели не нужны.

### Требования агента

Ubuntu 22.04 или 24.04 и KVM.

<details>
<summary>Обновление и удаление</summary>

Обновить на macOS. Настройки и добавленные серверы сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.0/scripts/update-macos.sh | bash
```

Обновить на Linux. Настройки и добавленные серверы сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.0/scripts/update-vps.sh | bash
```

Удалить с macOS. По умолчанию, в том числе Enter, данные сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.0/scripts/uninstall-macos.sh | bash
```

Удалить с Linux. По умолчанию, в том числе Enter, данные сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.0/scripts/uninstall-vps.sh | bash
```

</details>

<details>
<summary>Ещё экраны</summary>

![Маршрутизация](docs/screens/routing.png)

![Инструменты и бэкапы](docs/screens/tools.png)

![Диагностика](docs/screens/diagnostics.png)

</details>
