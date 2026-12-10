# GutPanel

[English](README.en.md)

Локальная панель для своих VPS: интерфейс и backend на компьютере владельца, агент на сервере слушает только loopback. Лицензия MIT.

## Требования

На Mac нужны Python 3.12, Node.js, npm и uv. На VPS — Linux и те же пакеты. Для агента — Ubuntu 22.04 или 24.04 и KVM. Если пакета нет, установщик называет только его и спрашивает, ставить ли. Порты 80 и 443 панели не нужны.

## Команды

Установить на Mac, в Терминале:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/install-macos.sh | bash
```

Установить на VPS, в SSH-сессии:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/install-vps.sh | bash
```

Обновить на Mac. Настройки и добавленные серверы сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/update-macos.sh | bash
```

Обновить на VPS. Настройки и добавленные серверы сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/update-vps.sh | bash
```

Удалить с Mac. По умолчанию, в том числе Enter, данные сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/uninstall-macos.sh | bash
```

Удалить с VPS. По умолчанию, в том числе Enter, данные сохраняются.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/uninstall-vps.sh | bash
```

## Интерфейс

![Обзор](docs/screens/overview.png)

![Маршрутизация](docs/screens/routing.png)

![Инструменты и бэкапы](docs/screens/tools.png)

![Диагностика](docs/screens/diagnostics.png)
