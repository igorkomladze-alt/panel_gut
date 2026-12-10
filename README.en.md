# GutPanel

[Русский](README.md)

A panel for your own VPS: SSH, monitoring, backups and client access. Available only from this computer. MIT license.

![Overview](docs/screens/overview.png)

## Quick start

macOS, in Terminal:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.1/scripts/install-macos.sh | bash
```

Linux, in an SSH session:

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.1/scripts/install-vps.sh | bash
```

### Panel requirements

Python 3.12, Node.js, npm, and uv. The same on macOS and Linux. The panel does not require Ubuntu and does not require KVM. If a package is missing, the installer names only that package and asks before installing it. Ports 80 and 443 are not required for the panel.

### Agent requirements

Ubuntu 22.04 or 24.04 and KVM.

<details>
<summary>Update and removal</summary>

Update on macOS. Settings and added servers are kept.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.1/scripts/update-macos.sh | bash
```

Update on Linux. Settings and added servers are kept.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.1/scripts/update-vps.sh | bash
```

Remove from macOS. The default, including Enter, keeps the data.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.1/scripts/uninstall-macos.sh | bash
```

Remove from Linux. The default, including Enter, keeps the data.

```bash
curl -fsSL https://github.com/igorkomladze-alt/panel_gut/raw/v0.4.1/scripts/uninstall-vps.sh | bash
```

</details>

<details>
<summary>More screens</summary>

![Routing](docs/screens/routing.png)

![Tools and backups](docs/screens/tools.png)

![Diagnostics](docs/screens/diagnostics.png)

</details>
