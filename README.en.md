# GutPanel

[Русский](README.md)

A local panel for your own VPS: the interface and backend stay on the owner's computer, and the agent on the server listens only on loopback. MIT license.

## Requirements

On a Mac: Python 3.12, Node.js, npm, and uv. On a VPS: Linux and the same packages. The agent needs Ubuntu 22.04 or 24.04 and KVM. If a package is missing, the installer names only that package and asks before installing it. Ports 80 and 443 are not required for the panel.

## Commands

Install on a Mac, in Terminal:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/install-macos.sh | bash
```

Install on a VPS, in an SSH session:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/install-vps.sh | bash
```

Update on a Mac. Settings and added servers are kept.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/update-macos.sh | bash
```

Update on a VPS. Settings and added servers are kept.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/update-vps.sh | bash
```

Remove from a Mac. The default, including Enter, keeps the data.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/uninstall-macos.sh | bash
```

Remove from a VPS. The default, including Enter, keeps the data.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/main/scripts/uninstall-vps.sh | bash
```

## Interface

![Overview](docs/screens/overview.png)

![Routing](docs/screens/routing.png)

![Tools and backups](docs/screens/tools.png)

![Diagnostics](docs/screens/diagnostics.png)
