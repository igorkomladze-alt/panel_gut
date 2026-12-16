from __future__ import annotations

import base64


def _load_logo_data_uri() -> str:
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
        "<rect width='64' height='64' rx='14' fill='#12141a'/>"
        "<path d='M32 10L12 32l20 22v-9L21 32l11-13V10z' fill='#2dd4bf'/>"
        "<path d='M32 10l20 22-20 22v-4l16-18-16-18V10z' fill='#34d399'/>"
        "</svg>"
    )
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def render_subscription_page(
    brand_title: str = "GutPanel",
    support_url: str = "",
) -> str:
    """Render self-contained mobile + desktop HTML subscription page in GutPanel's design language.

    Served internally by NGINX only to browser requests; VPN clients always
    receive the raw base64 payload + subscription headers.
    """
    logo_uri = _load_logo_data_uri()
    safe_brand = (
        brand_title.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
    safe_support = (
        support_url.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )

    html = _SUBPAGE_TEMPLATE
    html = html.replace("__BRAND_TITLE__", safe_brand)
    html = html.replace("__SUPPORT_URL__", safe_support or "#")
    html = html.replace("__SUPPORT_HIDDEN__", "" if safe_support else ' style="display:none"')
    html = html.replace("__LOGO_DATA_URI__", logo_uri)
    return html


_SUBPAGE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru" class="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="robots" content="noindex, nofollow" />
  <meta name="theme-color" content="#0a0b0d" id="themeMeta" />
  <title>__BRAND_TITLE__ — Подписка</title>
  <link rel="icon" href="__LOGO_DATA_URI__" />
  <script>
    (function () {
      try {
        var saved = localStorage.getItem("gutpanel.subpage.theme");
        if (saved === "light") {
          document.documentElement.classList.remove("dark");
        } else if (saved === "dark") {
          document.documentElement.classList.add("dark");
        }
      } catch (_) {}
    })();
  </script>
  <style>
    :root {
      --bg: #f6f7f9;
      --surface: #ffffff;
      --surface-elevated: #f8fafc;
      --surface-hover: #f1f4f8;
      --border: rgba(15, 23, 42, 0.09);
      --border-strong: rgba(15, 23, 42, 0.16);

      --text: #111318;
      --text-secondary: #4b5563;
      --text-muted: #6b7280;

      --accent: #0d9488;
      --accent-hover: #0f766e;
      --accent-fg: #ffffff;
      --accent-soft: rgba(13, 148, 136, 0.10);
      --accent-border: rgba(13, 148, 136, 0.28);

      --ok: #059669;
      --ok-soft: rgba(5, 150, 105, 0.10);
      --ok-border: rgba(5, 150, 105, 0.28);

      --warn: #d97706;
      --warn-soft: rgba(217, 119, 6, 0.10);
      --warn-border: rgba(217, 119, 6, 0.30);

      --err: #e11d48;
      --err-soft: rgba(225, 29, 72, 0.10);
      --err-border: rgba(225, 29, 72, 0.30);

      --pill-active-bg: #111318;
      --pill-active-fg: #ffffff;

      --radius-sm: 6px;
      --radius-md: 10px;
      --radius-lg: 14px;
      --shadow-popover: 0 12px 32px rgba(15, 23, 42, 0.14);

      --font-sans: "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "SF Pro Text", system-ui, sans-serif;
      --font-mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    .dark {
      --bg: #0a0b0d;
      --surface: #12141a;
      --surface-elevated: #171a22;
      --surface-hover: #1d212b;
      --border: rgba(255, 255, 255, 0.075);
      --border-strong: rgba(255, 255, 255, 0.14);

      --text: #e8eaed;
      --text-secondary: #a6adb8;
      --text-muted: #8b919a;

      --accent: #2dd4bf;
      --accent-hover: #5eead4;
      --accent-fg: #05221e;
      --accent-soft: rgba(45, 212, 191, 0.12);
      --accent-border: rgba(45, 212, 191, 0.30);

      --ok: #34d399;
      --ok-soft: rgba(52, 211, 153, 0.12);
      --ok-border: rgba(52, 211, 153, 0.30);

      --warn: #fbbf24;
      --warn-soft: rgba(251, 191, 36, 0.12);
      --warn-border: rgba(251, 191, 36, 0.32);

      --err: #fb7185;
      --err-soft: rgba(251, 113, 133, 0.12);
      --err-border: rgba(251, 113, 133, 0.32);

      --pill-active-bg: #f3f4f6;
      --pill-active-fg: #0a0b0d;

      --shadow-popover: 0 18px 44px rgba(0, 0, 0, 0.65);
    }

    *, *::before, *::after { box-sizing: border-box; }
    ::selection { background: var(--accent-soft); color: var(--text); }

    html {
      font-size: 16px;
      background-color: var(--bg);
      color: var(--text);
      -webkit-text-size-adjust: 100%;
    }
    body {
      margin: 0;
      min-height: 100dvh;
      background-color: var(--bg);
      color: var(--text);
      font-family: var(--font-sans);
      font-size: 15px;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
      -moz-osx-font-smoothing: grayscale;
      padding-bottom: env(safe-area-inset-bottom, 24px);
    }

    a { color: inherit; text-decoration: none; }
    button { font-family: inherit; cursor: pointer; }
    button:focus-visible, a:focus-visible, [tabindex]:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }

    .mono {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }

    /* Top Navigation Bar (GutPanel header style) */
    .topbar {
      border-bottom: 1px solid var(--border);
      background: var(--surface);
    }
    .topbar-inner {
      max-width: 1060px;
      margin: 0 auto;
      padding: 12px 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
    }
    .brand-logo {
      width: 32px;
      height: 32px;
      border-radius: 8px;
      border: 1px solid var(--border);
      display: block;
      flex-shrink: 0;
      background: #0a0b0d;
    }
    .brand-copy {
      min-width: 0;
      display: flex;
      flex-direction: column;
      line-height: 1.2;
    }
    .brand-name {
      font-size: 14.5px;
      font-weight: 600;
      letter-spacing: -0.01em;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .brand-host {
      font-family: var(--font-mono);
      font-size: 11.5px;
      color: var(--text-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .topbar-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }
    .icon-action {
      width: 34px;
      height: 34px;
      border-radius: var(--radius-sm);
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      color: var(--text-secondary);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
    }
    .icon-action:hover {
      background: var(--surface-hover);
      border-color: var(--border-strong);
      color: var(--text);
    }
    .icon-action svg { width: 16px; height: 16px; }

    .support-btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 34px;
      padding: 0 12px;
      border-radius: var(--radius-sm);
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      color: var(--text);
      font-size: 13px;
      font-weight: 500;
      transition: background 0.14s ease, border-color 0.14s ease;
    }
    .support-btn:hover {
      background: var(--surface-hover);
      border-color: var(--border-strong);
    }
    .support-btn svg { width: 14px; height: 14px; color: var(--text-muted); }

    /* Main Workspace Container */
    .container {
      max-width: 1060px;
      margin: 0 auto;
      padding: 24px 20px 56px;
      display: flex;
      flex-direction: column;
      gap: 24px;
    }

    /* Notice Banner */
    .notice {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 16px;
      border-radius: var(--radius-md);
      background: var(--err-soft);
      border: 1px solid var(--err-border);
      color: var(--text);
      font-size: 13.5px;
      flex-wrap: wrap;
    }
    .notice.show { display: flex; }

    /* Section Label (GutPanel uppercase hairline style) */
    .section-block {
      display: flex;
      flex-direction: column;
      gap: 12px;
      min-width: 0;
    }
    .section-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .section-label {
      margin: 0;
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--text-muted);
    }
    .section-meta {
      font-family: var(--font-mono);
      font-size: 12px;
      color: var(--text-muted);
    }

    /* Hero Grid (Identity Panel + QR Panel) */
    .hero-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 248px;
      gap: 14px;
      align-items: stretch;
    }

    .panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius-lg);
      min-width: 0;
    }

    .hero-panel {
      padding: 20px 22px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 16px;
    }

    .identity-row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .client-title {
      margin: 0;
      font-size: 22px;
      font-weight: 650;
      letter-spacing: -0.02em;
      line-height: 1.2;
      word-break: break-word;
    }
    .status-badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 3px 10px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 500;
      background: var(--ok-soft);
      border: 1px solid var(--ok-border);
      color: var(--ok);
      white-space: nowrap;
    }
    .status-badge.warn {
      background: var(--warn-soft);
      border-color: var(--warn-border);
      color: var(--warn);
    }
    .status-badge.err {
      background: var(--err-soft);
      border-color: var(--err-border);
      color: var(--err);
    }
    .status-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: currentColor;
      flex-shrink: 0;
    }
    .identity-meta {
      margin-top: 6px;
      font-family: var(--font-mono);
      font-size: 12.5px;
      color: var(--text-muted);
      line-height: 1.45;
      word-break: break-word;
    }

    /* Inset URL field (matching GutPanel Export modal) */
    .url-field {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 10px 12px;
      border-radius: var(--radius-md);
      background: var(--bg);
      border: 1px solid var(--border);
      cursor: pointer;
      transition: border-color 0.14s ease;
      min-width: 0;
    }
    .url-field:hover { border-color: var(--border-strong); }
    .url-value {
      font-family: var(--font-mono);
      font-size: 12.5px;
      color: var(--text-secondary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      flex: 1;
      min-width: 0;
      user-select: all;
    }
    .url-hint {
      font-size: 12px;
      font-weight: 500;
      color: var(--accent);
      flex-shrink: 0;
    }

    /* Buttons (GutPanel flat crisp geometry) */
    .btn-row {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 7px;
      height: 38px;
      padding: 0 14px;
      border-radius: var(--radius-md);
      font-size: 13.5px;
      font-weight: 600;
      border: 1px solid transparent;
      transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
      white-space: nowrap;
    }
    .btn svg { width: 15px; height: 15px; flex-shrink: 0; }
    .btn-primary {
      background: var(--accent);
      color: var(--accent-fg);
    }
    .btn-primary:hover { background: var(--accent-hover); }
    .btn-secondary {
      background: var(--surface-elevated);
      border-color: var(--border);
      color: var(--text);
    }
    .btn-secondary:hover {
      background: var(--surface-hover);
      border-color: var(--border-strong);
    }
    .btn-mobile-qr {
      display: none;
    }

    /* Desktop QR Panel */
    .qr-panel {
      padding: 18px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 10px;
      text-align: center;
    }
    .qr-tile {
      width: 172px;
      height: 172px;
      padding: 10px;
      border-radius: var(--radius-lg);
      background: #ffffff;
      border: 1px solid rgba(15, 23, 42, 0.08);
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
    }
    .qr-tile svg { width: 100%; height: 100%; display: block; }
    .qr-note {
      font-size: 12px;
      color: var(--text-muted);
      line-height: 1.35;
    }

    /* Resource-style Stat Grid (exact GutPanel overview tiles) */
    .stats-grid {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 12px;
    }
    .stat-tile {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius-lg);
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      min-width: 0;
    }
    .stat-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-size: 12.5px;
      color: var(--text-secondary);
    }
    .stat-top svg { width: 15px; height: 15px; color: var(--text-muted); flex-shrink: 0; }
    .stat-value {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      font-size: 22px;
      font-weight: 650;
      letter-spacing: -0.02em;
      line-height: 1.2;
      color: var(--text);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .stat-bar {
      height: 4px;
      border-radius: 99px;
      background: var(--surface-hover);
      overflow: hidden;
      margin-top: 2px;
      display: none;
    }
    .stat-bar-fill {
      height: 100%;
      width: 0%;
      background: var(--accent);
      border-radius: 99px;
      transition: width 0.25s ease;
    }
    .stat-sub {
      font-family: var(--font-mono);
      font-size: 12px;
      color: var(--text-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* Setup Controls + Unified 3-column Step Table (no nested cards) */
    .controls-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }
    .seg-bar {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      padding: 3px;
      border-radius: var(--radius-md);
      background: var(--surface);
      border: 1px solid var(--border);
      overflow-x: auto;
      max-width: 100%;
      scrollbar-width: none;
    }
    .seg-bar::-webkit-scrollbar { display: none; }
    .seg-btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 30px;
      padding: 0 11px;
      border-radius: 7px;
      border: none;
      background: transparent;
      color: var(--text-secondary);
      font-size: 13px;
      font-weight: 500;
      white-space: nowrap;
      flex-shrink: 0;
      transition: background 0.14s ease, color 0.14s ease;
    }
    .seg-btn:hover { color: var(--text); background: var(--surface-hover); }
    .seg-btn.active {
      background: var(--pill-active-bg);
      color: var(--pill-active-fg);
      font-weight: 600;
    }
    .seg-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--accent);
      flex-shrink: 0;
    }
    .seg-btn.active .seg-dot { background: var(--accent); }

    .app-tabs {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .app-tab {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 30px;
      padding: 0 11px;
      border-radius: 999px;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--text-secondary);
      font-size: 12.5px;
      font-weight: 500;
      transition: all 0.14s ease;
    }
    .app-tab:hover { color: var(--text); border-color: var(--border-strong); }
    .app-tab.active {
      background: var(--accent-soft);
      border-color: var(--accent-border);
      color: var(--accent);
      font-weight: 600;
    }

    .steps-panel {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      overflow: hidden;
    }
    .step-col {
      padding: 18px 20px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      min-width: 0;
    }
    .step-col + .step-col {
      border-left: 1px solid var(--border);
    }
    .step-head {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .step-idx {
      width: 22px;
      height: 22px;
      border-radius: 6px;
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      color: var(--text-secondary);
      font-family: var(--font-mono);
      font-size: 11.5px;
      font-weight: 600;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }
    .step-title {
      margin: 0;
      font-size: 14.5px;
      font-weight: 600;
      letter-spacing: -0.01em;
    }
    .step-desc {
      margin: 0;
      font-size: 13.5px;
      color: var(--text-secondary);
      line-height: 1.5;
      flex: 1;
    }
    .step-links {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 2px;
    }
    .step-link {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 32px;
      padding: 0 11px;
      border-radius: var(--radius-sm);
      font-size: 12.5px;
      font-weight: 500;
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      color: var(--text);
      transition: background 0.14s ease, border-color 0.14s ease;
    }
    .step-link:hover {
      background: var(--surface-hover);
      border-color: var(--border-strong);
    }
    .step-link.primary {
      background: var(--accent);
      border-color: transparent;
      color: var(--accent-fg);
      font-weight: 600;
    }
    .step-link.primary:hover { background: var(--accent-hover); }

    /* Server Keys Table/List (single panel with hairline dividers, GutPanel list pattern) */
    .keys-list {
      overflow: hidden;
    }
    .key-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 13px 18px;
      transition: background 0.12s ease;
    }
    .key-row + .key-row {
      border-top: 1px solid var(--border);
    }
    .key-row:hover { background: var(--surface-elevated); }
    .key-main {
      display: flex;
      align-items: center;
      gap: 12px;
      min-width: 0;
      flex: 1;
      flex-wrap: wrap;
    }
    .key-name {
      font-size: 14px;
      font-weight: 600;
      color: var(--text);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 100%;
    }
    .key-sub {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      min-width: 0;
    }
    .proto-pill {
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 500;
      padding: 2px 7px;
      border-radius: var(--radius-sm);
      background: var(--accent-soft);
      border: 1px solid var(--accent-border);
      color: var(--accent);
      white-space: nowrap;
    }
    .proto-pill.hy2 {
      background: var(--ok-soft);
      border-color: var(--ok-border);
      color: var(--ok);
    }
    .proto-pill.cascade {
      background: rgba(56, 189, 248, 0.14);
      border-color: rgba(56, 189, 248, 0.38);
      color: #38bdf8;
    }
    :root[data-theme="light"] .proto-pill.cascade {
      background: rgba(2, 132, 199, 0.10);
      border-color: rgba(2, 132, 199, 0.30);
      color: #0369a1;
    }
    .proto-pill.failover {
      background: rgba(245, 158, 11, 0.14);
      border-color: rgba(245, 158, 11, 0.38);
      color: #f59e0b;
    }
    :root[data-theme="light"] .proto-pill.failover {
      background: rgba(217, 119, 6, 0.10);
      border-color: rgba(217, 119, 6, 0.32);
      color: #b45309;
    }
    .key-row.is-cascade {
      border-color: rgba(56, 189, 248, 0.28);
    }
    .key-row.is-failover {
      border-color: rgba(245, 158, 11, 0.32);
    }
    .key-host {
      font-family: var(--font-mono);
      font-size: 12px;
      color: var(--text-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .key-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }
    .row-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      height: 32px;
      padding: 0 10px;
      border-radius: var(--radius-sm);
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      color: var(--text-secondary);
      font-size: 12.5px;
      font-weight: 500;
      transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
    }
    .row-btn:hover {
      background: var(--surface-hover);
      border-color: var(--border-strong);
      color: var(--text);
    }
    .row-btn svg { width: 14px; height: 14px; }

    .empty-state {
      padding: 24px 18px;
      text-align: center;
      font-size: 13.5px;
      color: var(--text-muted);
    }

    /* Footer */
    .footer {
      padding-top: 16px;
      border-top: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      font-size: 12.5px;
      color: var(--text-muted);
    }
    .footer a { color: var(--accent); font-weight: 500; }
    .footer a:hover { text-decoration: underline; text-underline-offset: 3px; }

    /* Modal (exact GutPanel Export & QR modal style) */
    .modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(5, 7, 11, 0.72);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 16px;
      z-index: 100;
    }
    .modal-backdrop.open { display: flex; }
    .modal {
      width: 100%;
      max-width: 390px;
      background: var(--surface);
      border: 1px solid var(--border-strong);
      border-radius: var(--radius-lg);
      padding: 20px;
      box-shadow: var(--shadow-popover);
    }
    .modal-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 16px;
    }
    .modal-title {
      margin: 0;
      font-size: 15.5px;
      font-weight: 600;
      word-break: break-word;
    }
    .modal-close {
      width: 30px;
      height: 30px;
      border-radius: var(--radius-sm);
      background: transparent;
      border: 1px solid transparent;
      color: var(--text-muted);
      font-size: 18px;
      line-height: 1;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }
    .modal-close:hover {
      background: var(--surface-hover);
      color: var(--text);
    }
    .modal-qr {
      width: 248px;
      height: 248px;
      margin: 0 auto 14px;
      padding: 12px;
      border-radius: var(--radius-lg);
      background: #ffffff;
      border: 1px solid rgba(15, 23, 42, 0.08);
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .modal-qr svg { width: 100%; height: 100%; display: block; }
    .modal-desc {
      margin: 0 0 14px;
      text-align: center;
      font-size: 13px;
      color: var(--text-secondary);
    }
    .modal-foot {
      padding-top: 12px;
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: flex-end;
    }

    /* Toast */
    .toast {
      position: fixed;
      left: 50%;
      bottom: calc(20px + env(safe-area-inset-bottom, 0px));
      transform: translate(-50%, 10px);
      background: var(--surface-elevated);
      border: 1px solid var(--border-strong);
      color: var(--text);
      padding: 9px 14px;
      border-radius: var(--radius-md);
      font-size: 13px;
      font-weight: 500;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.16s ease, transform 0.16s ease;
      z-index: 200;
      box-shadow: var(--shadow-popover);
      white-space: nowrap;
    }
    .toast.show { opacity: 1; transform: translate(-50%, 0); }

    /* Responsive Breakpoints */
    @media (max-width: 840px) {
      .hero-grid { grid-template-columns: minmax(0, 1fr); }
      .qr-panel { display: none; }
      .btn-mobile-qr { display: inline-flex; }
      .steps-panel { grid-template-columns: minmax(0, 1fr); }
      .step-col + .step-col {
        border-left: none;
        border-top: 1px solid var(--border);
      }
    }

    @media (max-width: 560px) {
      .topbar-inner { padding: 10px 14px; }
      .container { padding: 16px 14px 44px; gap: 20px; }
      .hero-panel { padding: 16px; }
      .client-title { font-size: 20px; }
      .stats-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
      .stat-tile { padding: 13px 14px; }
      .stat-tile:nth-child(3) { grid-column: 1 / -1; }
      .stat-value { font-size: 19px; }
      .btn-primary { flex: 1 1 100%; width: 100%; height: 42px; }
      .btn-secondary { flex: 1 1 0; min-width: 0; height: 40px; }
      .btn-mobile-qr { flex: 0 0 auto; height: 40px; }
      .step-col { padding: 15px 16px; }
      .key-row { padding: 12px 14px; }
      .key-main { flex-direction: column; align-items: flex-start; gap: 5px; }
      .row-btn-label { display: none; }
      .row-btn { width: 34px; padding: 0; }
      .key-host { display: none; }
    }

    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after {
        animation-duration: 0.01ms !important;
        transition-duration: 0.01ms !important;
      }
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <img class="brand-logo" src="__LOGO_DATA_URI__" alt="__BRAND_TITLE__" width="32" height="32" />
        <div class="brand-copy">
          <span class="brand-name">__BRAND_TITLE__</span>
          <span class="brand-host" id="brandHost"></span>
        </div>
      </div>
      <div class="topbar-actions">
        <button type="button" class="icon-action" id="themeToggle" title="Переключить тему" aria-label="Переключить тему">
          <svg id="themeIconSun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
          </svg>
          <svg id="themeIconMoon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="display:none;">
            <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>
          </svg>
        </button>
        <a class="support-btn" href="__SUPPORT_URL__" target="_blank" rel="noopener noreferrer"__SUPPORT_HIDDEN__>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>
          </svg>
          Поддержка
        </a>
      </div>
    </div>
  </header>

  <main class="container">
    <div id="errorNotice" class="notice" role="alert">
      <span id="errorText">Не удалось получить данные подписки. Ссылка ниже по-прежнему доступна для копирования.</span>
      <button type="button" class="step-link" id="retryBtn">Повторить</button>
    </div>

    <section class="hero-grid" aria-label="Подписка">
      <div class="panel hero-panel">
        <div>
          <div class="identity-row">
            <h1 class="client-title" id="clientName">Загрузка…</h1>
            <span class="status-badge" id="statusPill">
              <span class="status-dot" aria-hidden="true"></span>
              <span id="statusText">Активна</span>
            </span>
          </div>
          <div class="identity-meta" id="identityMeta">Проверка параметров подписки…</div>
        </div>

        <div class="url-field" id="urlBox" role="button" tabindex="0" title="Нажмите, чтобы скопировать ссылку подписки">
          <span class="url-value" id="subUrlText"></span>
          <span class="url-hint">Копировать</span>
        </div>

        <div class="btn-row">
          <a class="btn btn-primary" id="primaryImportBtn" href="#">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M12 5v14M5 12h14"/>
            </svg>
            <span id="primaryImportLabel">Добавить в Happ</span>
          </a>
          <button type="button" class="btn btn-secondary" id="copySubBtn">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
            </svg>
            Скопировать ссылку
          </button>
          <button type="button" class="btn btn-secondary btn-mobile-qr" id="mobileQrBtn" aria-label="Показать QR-код">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v3h-3M14 20h6v-3"/>
            </svg>
            QR
          </button>
        </div>
      </div>

      <aside class="panel qr-panel" aria-label="QR-код подписки">
        <div class="qr-tile" id="desktopQrFrame" role="button" tabindex="0" title="Увеличить QR-код"></div>
        <div class="qr-note">Отсканируйте в Happ или нажмите, чтобы увеличить</div>
      </aside>
    </section>

    <section class="section-block" aria-label="Параметры доступа">
      <div class="section-bar">
        <h2 class="section-label">Параметры доступа</h2>
        <span class="section-meta" id="intervalMeta"></span>
      </div>
      <div class="stats-grid">
        <div class="stat-tile">
          <div class="stat-top">
            <span>Срок действия</span>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>
            </svg>
          </div>
          <div class="stat-value" id="expireVal">—</div>
          <div class="stat-sub" id="expireSub">Загрузка…</div>
        </div>

        <div class="stat-tile">
          <div class="stat-top">
            <span>Устройства</span>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>
            </svg>
          </div>
          <div class="stat-value" id="devicesVal">—</div>
          <div class="stat-sub" id="devicesSub">Активных сессий</div>
        </div>

        <div class="stat-tile">
          <div class="stat-top">
            <span>Трафик</span>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M7 17L17 7M17 7H9M17 7v8"/>
            </svg>
          </div>
          <div class="stat-value" id="trafficVal">—</div>
          <div class="stat-bar" id="trafficBar"><div class="stat-bar-fill" id="trafficBarFill"></div></div>
          <div class="stat-sub" id="trafficSub">&nbsp;</div>
        </div>
      </div>
    </section>

    <section class="section-block" aria-label="Установка и подключение">
      <div class="section-bar">
        <h2 class="section-label">Установка и подключение</h2>
        <span class="section-meta" id="platformHint"></span>
      </div>
      <div class="controls-row">
        <div class="seg-bar" id="platformTabs" role="tablist"></div>
        <div class="app-tabs" id="appPills"></div>
      </div>
      <div class="panel steps-panel" id="stepsGrid"></div>
    </section>

    <section class="section-block" aria-label="Серверы и ключи">
      <div class="section-bar">
        <h2 class="section-label">Серверы и ключи</h2>
        <span class="section-meta" id="keysCount">Загрузка…</span>
      </div>
      <div class="panel keys-list" id="keysGrid"></div>
    </section>

    <footer class="footer">
      <span>__BRAND_TITLE__ · Все локации обновляются автоматически по этой ссылке</span>
      <a href="__SUPPORT_URL__" target="_blank" rel="noopener noreferrer"__SUPPORT_HIDDEN__>Написать в поддержку</a>
    </footer>
  </main>

  <div class="modal-backdrop" id="qrModal" role="dialog" aria-modal="true" aria-labelledby="qrModalTitle">
    <div class="modal">
      <div class="modal-head">
        <h3 class="modal-title" id="qrModalTitle">QR-код подписки</h3>
        <button type="button" class="modal-close" id="qrModalClose" aria-label="Закрыть">&times;</button>
      </div>
      <div class="modal-qr" id="qrModalSvg"></div>
      <p class="modal-desc" id="qrModalDesc">Отсканируйте QR-код в приложении</p>
      <div class="modal-foot">
        <button type="button" class="btn btn-primary" id="qrModalCopy">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
          </svg>
          Копировать
        </button>
      </div>
    </div>
  </div>

  <div class="toast" id="toast" role="status" aria-live="polite"></div>

  <script>
  (function () {
    "use strict";

    /* ---------- Compact ISO/IEC 18004 QR Code Generator (Byte mode, v1..v20, ECC L/M) ---------- */
    const QR = (function () {
      const EXP = new Uint8Array(512);
      const LOG = new Uint8Array(256);
      let x = 1;
      for (let i = 0; i < 255; i++) {
        EXP[i] = x;
        LOG[x] = i;
        x <<= 1;
        if (x & 0x100) x ^= 0x11d;
      }
      for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];

      function gfMul(a, b) {
        return a === 0 || b === 0 ? 0 : EXP[LOG[a] + LOG[b]];
      }

      function rsPoly(deg) {
        let p = [1];
        for (let i = 0; i < deg; i++) {
          const next = new Array(p.length + 1).fill(0);
          for (let j = 0; j < p.length; j++) {
            next[j] ^= p[j];
            next[j + 1] ^= gfMul(p[j], EXP[i]);
          }
          p = next;
        }
        return p;
      }

      function rsRemainder(data, ecLen) {
        const gen = rsPoly(ecLen);
        const rem = new Uint8Array(ecLen);
        for (let i = 0; i < data.length; i++) {
          const factor = data[i] ^ rem[0];
          rem.copyWithin(0, 1);
          rem[ecLen - 1] = 0;
          if (factor !== 0) {
            for (let j = 0; j < ecLen; j++) {
              rem[j] ^= gfMul(gen[j + 1], factor);
            }
          }
        }
        return rem;
      }

      const EC_BLOCKS = {
        L: [
          null,
          [7,1],[10,1],[15,1],[20,1],[26,1],[18,2],[20,2],[24,2],[30,2],[18,4],
          [20,4],[24,4],[26,4],[30,4],[22,6],[24,6],[28,6],[30,6],[28,7],[28,8]
        ],
        M: [
          null,
          [10,1],[16,1],[26,1],[18,2],[24,2],[16,4],[18,4],[22,4],[22,5],[26,5],
          [30,5],[22,8],[22,9],[24,9],[24,10],[28,10],[28,11],[26,13],[26,14],[26,16]
        ]
      };
      const FORMAT_ECC = { L: 1, M: 0 };

      function totalCodewords(ver) {
        const size = ver * 4 + 17;
        let bits = size * size - 192;
        if (ver > 1) {
          const n = Math.floor(ver / 7) + 2;
          bits -= (n * n - 3) * 25;
          bits += (n - 2) * 2 * 5;
        }
        bits -= (size - 16) * 2;
        bits -= 31;
        if (ver >= 7) bits -= 36;
        return Math.floor(bits / 8);
      }

      function alignmentCenters(ver) {
        if (ver === 1) return [];
        const n = Math.floor(ver / 7) + 2;
        const step = ver === 32 ? 26 : Math.ceil((ver * 4 + 4) / (n * 2 - 2)) * 2;
        const res = [6];
        for (let pos = ver * 4 + 10; res.length < n; pos -= step) {
          res.splice(1, 0, pos);
        }
        return res;
      }

      function encode(text) {
        const bytes = new TextEncoder().encode(text);
        const level = bytes.length <= 120 ? "M" : "L";
        let ver = 0;
        let dataCap = 0;
        for (let v = 1; v <= 20; v++) {
          const [ecLen, blocks] = EC_BLOCKS[level][v];
          const cap = totalCodewords(v) - ecLen * blocks;
          const headerBytes = v >= 10 ? 3 : 2;
          if (bytes.length + headerBytes <= cap) {
            ver = v;
            dataCap = cap;
            break;
          }
        }
        if (!ver) throw new Error("QR payload too large");

        const bits = [];
        const pushBits = (val, len) => {
          for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
        };
        pushBits(0b0100, 4);
        pushBits(bytes.length, ver >= 10 ? 16 : 8);
        for (let i = 0; i < bytes.length; i++) pushBits(bytes[i], 8);
        const capBits = dataCap * 8;
        pushBits(0, Math.min(4, capBits - bits.length));
        while (bits.length % 8 !== 0) bits.push(0);
        const pads = [0xec, 0x11];
        let pIdx = 0;
        while (bits.length < capBits) {
          pushBits(pads[pIdx & 1], 8);
          pIdx++;
        }
        const dataBytes = new Uint8Array(dataCap);
        for (let i = 0; i < dataCap; i++) {
          let b = 0;
          for (let j = 0; j < 8; j++) b = (b << 1) | bits[i * 8 + j];
          dataBytes[i] = b;
        }

        const [ecLen, numBlocks] = EC_BLOCKS[level][ver];
        const totalCW = totalCodewords(ver);
        const numShort = numBlocks - (totalCW % numBlocks);
        const shortDataLen = Math.floor(totalCW / numBlocks) - ecLen;
        const dataBlocks = [];
        const ecBlocks = [];
        let offset = 0;
        for (let i = 0; i < numBlocks; i++) {
          const len = shortDataLen + (i >= numShort ? 1 : 0);
          const blk = dataBytes.slice(offset, offset + len);
          offset += len;
          dataBlocks.push(blk);
          ecBlocks.push(rsRemainder(blk, ecLen));
        }
        const allCW = [];
        for (let i = 0; i < shortDataLen + 1; i++) {
          for (let b = 0; b < numBlocks; b++) {
            if (i < dataBlocks[b].length) allCW.push(dataBlocks[b][i]);
          }
        }
        for (let i = 0; i < ecLen; i++) {
          for (let b = 0; b < numBlocks; b++) allCW.push(ecBlocks[b][i]);
        }

        const size = ver * 4 + 17;
        const mat = Array.from({ length: size }, () => new Uint8Array(size));
        const isFn = Array.from({ length: size }, () => new Uint8Array(size));
        const setFn = (r, c, dark) => {
          if (r >= 0 && r < size && c >= 0 && c < size) {
            mat[r][c] = dark ? 1 : 0;
            isFn[r][c] = 1;
          }
        };

        for (let i = 0; i < size; i++) {
          setFn(6, i, (i & 1) === 0);
          setFn(i, 6, (i & 1) === 0);
        }
        const drawFinder = (r0, c0) => {
          for (let dr = -1; dr <= 7; dr++) {
            for (let dc = -1; dc <= 7; dc++) {
              const dist = Math.max(Math.abs(dr - 3), Math.abs(dc - 3));
              setFn(r0 + dr, c0 + dc, dist !== 2 && dist !== 4);
            }
          }
        };
        drawFinder(0, 0);
        drawFinder(0, size - 7);
        drawFinder(size - 7, 0);

        const centers = alignmentCenters(ver);
        for (let i = 0; i < centers.length; i++) {
          for (let j = 0; j < centers.length; j++) {
            if ((i === 0 && j === 0) || (i === 0 && j === centers.length - 1) || (i === centers.length - 1 && j === 0)) continue;
            const cr = centers[i], cc = centers[j];
            for (let dr = -2; dr <= 2; dr++) {
              for (let dc = -2; dc <= 2; dc++) {
                setFn(cr + dr, cc + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1);
              }
            }
          }
        }

        for (let i = 0; i <= 5; i++) { setFn(8, i, 0); setFn(i, 8, 0); }
        setFn(8, 7, 0); setFn(8, 8, 0); setFn(7, 8, 0);
        for (let i = 0; i < 8; i++) setFn(8, size - 1 - i, 0);
        for (let i = 0; i < 7; i++) setFn(size - 1 - i, 8, 0);
        setFn(size - 8, 8, 1);

        if (ver >= 7) {
          let rem = ver;
          for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
          const vBits = (ver << 12) | rem;
          for (let i = 0; i < 18; i++) {
            const bit = (vBits >>> i) & 1;
            const a = size - 11 + (i % 3);
            const b = Math.floor(i / 3);
            setFn(a, b, bit);
            setFn(b, a, bit);
          }
        }

        let bitIdx = 0;
        const totalBits = allCW.length * 8;
        for (let right = size - 1; right >= 1; right -= 2) {
          if (right === 6) right = 5;
          for (let vert = 0; vert < size; vert++) {
            const upward = (((right + 1) & 2) === 0);
            const r = upward ? size - 1 - vert : vert;
            for (let j = 0; j < 2; j++) {
              const c = right - j;
              if (!isFn[r][c]) {
                let bit = 0;
                if (bitIdx < totalBits) {
                  bit = (allCW[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
                  bitIdx++;
                }
                mat[r][c] = bit;
              }
            }
          }
        }

        function writeFormat(grid, mask) {
          const data = (FORMAT_ECC[level] << 3) | mask;
          let rem = data;
          for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
          const fBits = ((data << 10) | rem) ^ 0x5412;
          for (let i = 0; i <= 5; i++) grid[8][i] = (fBits >>> (14 - i)) & 1;
          grid[8][7] = (fBits >>> 8) & 1;
          grid[8][8] = (fBits >>> 7) & 1;
          grid[7][8] = (fBits >>> 6) & 1;
          for (let i = 9; i < 15; i++) grid[14 - i][8] = (fBits >>> (14 - i)) & 1;
          for (let i = 0; i < 8; i++) grid[8][size - 1 - i] = (fBits >>> i) & 1;
          for (let i = 8; i < 15; i++) grid[size - 15 + i][8] = (fBits >>> i) & 1;
          grid[size - 8][8] = 1;
        }

        const maskFns = [
          (r, c) => (r + c) % 2 === 0,
          (r, c) => r % 2 === 0,
          (r, c) => c % 3 === 0,
          (r, c) => (r + c) % 3 === 0,
          (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
          (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
          (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
          (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0
        ];

        function penalty(grid) {
          let score = 0;
          let dark = 0;
          for (let r = 0; r < size; r++) {
            let runR = 1, runC = 1;
            for (let c = 0; c < size; c++) {
              dark += grid[r][c];
              if (c > 0) {
                if (grid[r][c] === grid[r][c - 1]) {
                  runR++;
                  if (runR === 5) score += 3;
                  else if (runR > 5) score += 1;
                } else runR = 1;
                if (grid[c][r] === grid[c - 1][r]) {
                  runC++;
                  if (runC === 5) score += 3;
                  else if (runC > 5) score += 1;
                } else runC = 1;
              }
              if (r < size - 1 && c < size - 1) {
                const v = grid[r][c];
                if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) score += 3;
              }
            }
          }
          const k = Math.abs(Math.floor((dark * 100) / (size * size) - 50));
          score += Math.floor(k / 5) * 10;
          return score;
        }

        let bestGrid = null;
        let bestScore = Infinity;
        for (let m = 0; m < 8; m++) {
          const g = mat.map((row) => Uint8Array.from(row));
          const fn = maskFns[m];
          for (let r = 0; r < size; r++) {
            for (let c = 0; c < size; c++) {
              if (!isFn[r][c] && fn(r, c)) g[r][c] ^= 1;
            }
          }
          writeFormat(g, m);
          const sc = penalty(g);
          if (sc < bestScore) {
            bestScore = sc;
            bestGrid = g;
          }
        }
        return bestGrid;
      }

      function toSvg(text) {
        const grid = encode(text);
        const n = grid.length;
        const quiet = 3;
        const dim = n + quiet * 2;
        const parts = [];
        for (let r = 0; r < n; r++) {
          let c = 0;
          while (c < n) {
            if (!grid[r][c]) { c++; continue; }
            const start = c;
            while (c < n && grid[r][c]) c++;
            parts.push(`M${start + quiet},${r + quiet}h${c - start}v1h-${c - start}z`);
          }
        }
        return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${dim} ${dim}" shape-rendering="crispEdges"><rect width="${dim}" height="${dim}" fill="#ffffff"/><path fill="#111318" d="${parts.join("")}"/></svg>`;
      }

      return { toSvg };
    })();

    /* ---------- Theme Toggle ---------- */
    function syncThemeUi() {
      const isDark = document.documentElement.classList.contains("dark");
      document.getElementById("themeIconSun").style.display = isDark ? "" : "none";
      document.getElementById("themeIconMoon").style.display = isDark ? "none" : "";
      const meta = document.getElementById("themeMeta");
      if (meta) meta.setAttribute("content", isDark ? "#0a0b0d" : "#f6f7f9");
    }

    document.getElementById("themeToggle").addEventListener("click", () => {
      const isDark = document.documentElement.classList.toggle("dark");
      try { localStorage.setItem("gutpanel.subpage.theme", isDark ? "dark" : "light"); } catch (_) {}
      syncThemeUi();
    });
    syncThemeUi();

    /* ---------- Helpers ---------- */
    const SUB_URL = window.location.origin + window.location.pathname;
    const RAW_URL = window.location.pathname + "?format=raw";

    let toastTimer = null;
    function showToast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove("show"), 2200);
    }

    async function copyText(text, okMsg) {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
          showToast(okMsg || "Скопировано");
          return;
        }
      } catch (_) {}
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.cssText = "position:fixed;top:-9999px;left:-9999px;opacity:0;";
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        showToast(okMsg || "Скопировано");
      } catch (_) {
        showToast("Скопируйте ссылку вручную");
      } finally {
        document.body.removeChild(ta);
      }
    }

    function decodeBase64Utf8(b64) {
      const norm = b64.replace(/-/g, "+").replace(/_/g, "/").replace(/\s+/g, "");
      const pad = norm.length % 4 ? norm + "=".repeat(4 - (norm.length % 4)) : norm;
      const bin = atob(pad);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return new TextDecoder("utf-8").decode(bytes);
    }

    function formatBytes(bytes) {
      if (!bytes || bytes <= 0) return "0 ГБ";
      const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
      let idx = 0;
      let val = bytes;
      while (val >= 1024 && idx < units.length - 1) {
        val /= 1024;
        idx++;
      }
      return (val >= 100 || idx < 2 ? Math.round(val) : val.toFixed(1)) + " " + units[idx];
    }

    function formatDateRu(tsSec) {
      const d = new Date(tsSec * 1000);
      return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short", year: "numeric" }).replace(/\s*г\.$/, "");
    }

    function parseUserInfo(header) {
      const out = { upload: 0, download: 0, total: 0, expire: 0 };
      if (!header) return out;
      header.split(";").forEach((part) => {
        const [k, v] = part.trim().split("=");
        if (k && v && k in out) out[k] = Number(v) || 0;
      });
      return out;
    }

    function parseTitle(rawTitle) {
      if (!rawTitle) return "__BRAND_TITLE__";
      let t = rawTitle.trim();
      if (t.toLowerCase().startsWith("base64:")) {
        try { t = decodeBase64Utf8(t.slice(7)); } catch (_) {}
      }
      t = t.replace(/^GutPanel\s*[·•-]\s*/i, "").trim();
      return t || "__BRAND_TITLE__";
    }

    function parseProxyUri(uri, index) {
      const hashIdx = uri.indexOf("#");
      let label = `Профиль ${index + 1}`;
      if (hashIdx !== -1) {
        const rawFrag = uri.slice(hashIdx + 1);
        try { label = decodeURIComponent(rawFrag) || label; } catch (_) { label = rawFrag || label; }
      }
      const lower = uri.toLowerCase();
      let proto = "Proxy";
      let badgeCls = "";
      let hostPort = "";
      let path = "";
      try {
        const u = new URL(uri);
        hostPort = u.hostname ? (u.port ? `${u.hostname}:${u.port}` : u.hostname) : "";
        path = u.searchParams.get("path") || "";
        if (lower.startsWith("vless://")) {
          const flow = (u.searchParams.get("flow") || "").toLowerCase();
          const type = (u.searchParams.get("type") || "").toLowerCase();
          if (flow.includes("vision")) proto = "VLESS Vision";
          else if (type === "xhttp" || type === "splithttp") proto = "VLESS XHTTP";
          else proto = "VLESS";
        } else if (lower.startsWith("hysteria2://") || lower.startsWith("hy2://")) {
          proto = "Hysteria2";
          badgeCls = "hy2";
        } else if (lower.startsWith("trojan://")) {
          proto = "Trojan";
        } else if (lower.startsWith("ss://")) {
          proto = "Shadowsocks";
        }
      } catch (_) {
        if (lower.startsWith("hysteria2://") || lower.startsWith("hy2://")) { proto = "Hysteria2"; badgeCls = "hy2"; }
        else if (lower.startsWith("vless://")) proto = "VLESS";
      }
      const isFailover = /резерв|failover/i.test(label);
      const isCascade = !isFailover && (path.startsWith("/xh-") || /каскад|мост|cascade/i.test(label));
      return { uri, label, proto, badgeCls, hostPort, isCascade, isFailover };
    }

    /* ---------- Platforms & Guides ---------- */
    function detectPlatform() {
      const ua = navigator.userAgent || "";
      if (/AppleTV/i.test(ua)) return "tv";
      if (/Android.*TV|SmartTV|BRAVIA|AFTB|AFTT|AFTM/i.test(ua)) return "tv";
      if (/iPhone|iPad|iPod/i.test(ua)) return "ios";
      if (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1) return "ios";
      if (/Android/i.test(ua)) return "android";
      if (/Macintosh|Mac OS X/i.test(ua)) return "macos";
      if (/Windows/i.test(ua)) return "windows";
      if (/Linux/i.test(ua)) return "linux";
      return "ios";
    }

    const PLAT_NAMES = {
      ios: "iOS", android: "Android", macos: "macOS", windows: "Windows", linux: "Linux", tv: "TV"
    };

    function buildPlatforms(subUrl, userName) {
      const encSub = encodeURIComponent(subUrl);
      const encName = encodeURIComponent(userName || "GutPanel");
      return [
        {
          id: "ios",
          label: "iOS",
          apps: [
            {
              name: "Happ",
              recommended: true,
              steps: [
                {
                  title: "Установите Happ",
                  desc: "Откройте App Store и установите приложение. При первом запуске разрешите добавление VPN-профиля.",
                  buttons: [
                    { label: "App Store (RU)", href: "https://apps.apple.com/ru/app/happ-proxy-utility/id6783623643" },
                    { label: "App Store (Global)", href: "https://apps.apple.com/us/app/happ-proxy-utility/id6504287215" }
                  ]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже — Happ откроется и импортирует все серверы и правила маршрутизации.",
                  buttons: [{ label: "Добавить в Happ", href: `happ://add/${subUrl}`, primary: true }]
                },
                {
                  title: "Подключитесь",
                  desc: "Выберите локацию и включите VPN. Список серверов обновляется кнопкой обновления внутри Happ."
                }
              ]
            },
            {
              name: "Streisand",
              steps: [
                {
                  title: "Установите Streisand",
                  desc: "Скачайте приложение из App Store и подтвердите разрешение на создание VPN-конфигурации.",
                  buttons: [{ label: "App Store", href: "https://apps.apple.com/ru/app/streisand/id6450534064" }]
                },
                {
                  title: "Импортируйте подписку",
                  desc: "Нажмите кнопку ниже или добавьте скопированную ссылку через «+ → Импорт из буфера».",
                  buttons: [{ label: "Открыть в Streisand", href: `streisand://import/${subUrl}`, primary: true }]
                },
                {
                  title: "Включите VPN",
                  desc: "Выберите узел в списке и переведите главный переключатель."
                }
              ]
            },
            {
              name: "Shadowrocket",
              steps: [
                {
                  title: "Установите Shadowrocket",
                  desc: "Установите клиент из App Store (платное приложение).",
                  buttons: [{ label: "App Store", href: "https://apps.apple.com/ru/app/shadowrocket/id932747118" }]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже или вставьте ссылку вручную как подписку типа Subscribe.",
                  buttons: [{ label: "Открыть в Shadowrocket", href: `shadowrocket://add/${subUrl}#${encName}`, primary: true }]
                },
                {
                  title: "Включите соединение",
                  desc: "Выберите нужный сервер и активируйте переключатель сверху."
                }
              ]
            }
          ]
        },
        {
          id: "android",
          label: "Android",
          apps: [
            {
              name: "Happ",
              recommended: true,
              steps: [
                {
                  title: "Установите Happ",
                  desc: "Установите из Google Play или скачайте официальный APK.",
                  buttons: [
                    { label: "Google Play", href: "https://play.google.com/store/apps/details?id=com.happproxy" },
                    { label: "Скачать APK", href: "https://github.com/Happ-proxy/happ-android/releases/latest/download/Happ.apk" }
                  ]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже — Happ автоматически добавит все доступные серверы.",
                  buttons: [{ label: "Добавить в Happ", href: `happ://add/${subUrl}`, primary: true }]
                },
                {
                  title: "Запустите VPN",
                  desc: "Выберите локацию, нажмите «Подключиться» и подтвердите системный запрос VPN."
                }
              ]
            },
            {
              name: "FlClashX",
              steps: [
                {
                  title: "Скачайте FlClashX",
                  desc: "Установите универсальный APK для Android.",
                  buttons: [{ label: "Скачать APK", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-android-universal.apk" }]
                },
                {
                  title: "Импортируйте профиль",
                  desc: "Нажмите кнопку ниже или вставьте ссылку в разделе «Профили».",
                  buttons: [{ label: "Открыть в FlClashX", href: `flclashx://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Подключитесь",
                  desc: "Выберите профиль и запустите подключение."
                }
              ]
            },
            {
              name: "v2rayNG",
              steps: [
                {
                  title: "Скачайте v2rayNG",
                  desc: "Установите актуальный релиз v2rayNG для Android.",
                  buttons: [{ label: "Релизы GitHub", href: "https://github.com/2dust/v2rayNG/releases/latest" }]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже или добавьте ссылку через «Настройки подписки» и обновите.",
                  buttons: [{ label: "Открыть в v2rayNG", href: `v2rayng://install-config?name=${encName}&url=${encSub}`, primary: true }]
                },
                {
                  title: "Включите VPN",
                  desc: "Выберите сервер и нажмите кнопку подключения внизу экрана."
                }
              ]
            }
          ]
        },
        {
          id: "macos",
          label: "macOS",
          apps: [
            {
              name: "Happ",
              recommended: true,
              steps: [
                {
                  title: "Установите Happ",
                  desc: "Скачайте Happ в App Store (Apple Silicon).",
                  buttons: [
                    { label: "App Store (RU)", href: "https://apps.apple.com/ru/app/happ-proxy-utility/id6783623643" },
                    { label: "App Store (Global)", href: "https://apps.apple.com/us/app/happ-proxy-utility/id6504287215" }
                  ]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже — подписка откроется и сохранится в Happ.",
                  buttons: [{ label: "Добавить в Happ", href: `happ://add/${subUrl}`, primary: true }]
                },
                {
                  title: "Подключитесь",
                  desc: "Выберите локацию и включите VPN. При изменении серверов нажмите обновление в Happ."
                }
              ]
            },
            {
              name: "FlClashX",
              steps: [
                {
                  title: "Скачайте FlClashX",
                  desc: "Выберите образ DMG под ваш процессор Mac и перенесите в «Программы».",
                  buttons: [
                    { label: "Apple Silicon", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-macos-arm64.dmg" },
                    { label: "Intel", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-macos-amd64.dmg" }
                  ]
                },
                {
                  title: "Импортируйте профиль",
                  desc: "Запустите приложение и нажмите кнопку ниже.",
                  buttons: [{ label: "Открыть в FlClashX", href: `flclashx://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Включите TUN",
                  desc: "Активируйте системный прокси или режим TUN для всего трафика."
                }
              ]
            },
            {
              name: "Koala Clash",
              steps: [
                {
                  title: "Скачайте Koala Clash",
                  desc: "Установите DMG под вашу архитектуру Mac.",
                  buttons: [
                    { label: "Apple Silicon", href: "https://github.com/coolcoala/clash-verge-rev-lite/releases/latest/download/Koala.Clash_aarch64.dmg" },
                    { label: "Intel", href: "https://github.com/coolcoala/clash-verge-rev-lite/releases/latest/download/Koala.Clash_x64.dmg" }
                  ]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже или вставьте ссылку в разделе «Профили».",
                  buttons: [{ label: "Открыть в Koala Clash", href: `koala-clash://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Включите прокси",
                  desc: "Выберите профиль и включите системный прокси или TUN."
                }
              ]
            }
          ]
        },
        {
          id: "windows",
          label: "Windows",
          apps: [
            {
              name: "Happ",
              recommended: true,
              steps: [
                {
                  title: "Установите Happ",
                  desc: "Скачайте и запустите установщик Happ для Windows x64.",
                  buttons: [{ label: "Скачать (.exe x64)", href: "https://github.com/Happ-proxy/happ-desktop/releases/latest/download/setup-Happ.x64.exe" }]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже или вставьте скопированную ссылку в окно Happ.",
                  buttons: [{ label: "Добавить в Happ", href: `happ://add/${subUrl}`, primary: true }]
                },
                {
                  title: "Включите VPN",
                  desc: "Выберите локацию и нажмите кнопку подключения."
                }
              ]
            },
            {
              name: "FlClashX",
              steps: [
                {
                  title: "Скачайте FlClashX",
                  desc: "Загрузите установщик для вашей архитектуры Windows.",
                  buttons: [
                    { label: "Windows x64", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-windows-amd64-setup.exe" },
                    { label: "Windows ARM64", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-windows-arm64-setup.exe" }
                  ]
                },
                {
                  title: "Импортируйте профиль",
                  desc: "Нажмите кнопку ниже для автоимпорта.",
                  buttons: [{ label: "Открыть в FlClashX", href: `flclashx://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Подключитесь",
                  desc: "Выберите профиль и включите системный прокси или TUN."
                }
              ]
            },
            {
              name: "Koala Clash",
              steps: [
                {
                  title: "Скачайте Koala Clash",
                  desc: "Установите клиент для Windows x64.",
                  buttons: [{ label: "Windows x64 (.exe)", href: "https://github.com/coolcoala/clash-verge-rev-lite/releases/latest/download/Koala.Clash_x64-setup.exe" }]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже или вставьте ссылку вручную.",
                  buttons: [{ label: "Открыть в Koala Clash", href: `koala-clash://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Включите прокси",
                  desc: "Выберите локацию и активируйте системный прокси."
                }
              ]
            }
          ]
        },
        {
          id: "linux",
          label: "Linux",
          apps: [
            {
              name: "FlClashX",
              recommended: true,
              steps: [
                {
                  title: "Скачайте пакет",
                  desc: "Выберите формат для вашего дистрибутива Linux.",
                  buttons: [
                    { label: ".deb", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-linux-amd64.deb" },
                    { label: "AppImage", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-linux-amd64.AppImage" },
                    { label: ".rpm", href: "https://github.com/pluralplay/FlClashX/releases/latest/download/FlClashX-linux-amd64.rpm" }
                  ]
                },
                {
                  title: "Добавьте подписку",
                  desc: "Нажмите кнопку ниже или вставьте скопированную ссылку в приложении.",
                  buttons: [{ label: "Открыть в FlClashX", href: `flclashx://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Подключитесь",
                  desc: "Выберите сервер и включите системный прокси или TUN."
                }
              ]
            },
            {
              name: "Koala Clash",
              steps: [
                {
                  title: "Скачайте пакет",
                  desc: "Выберите пакет для Debian/Ubuntu или Fedora/RPM.",
                  buttons: [
                    { label: ".deb", href: "https://github.com/coolcoala/clash-verge-rev-lite/releases/latest/download/Koala.Clash_amd64.deb" },
                    { label: ".rpm", href: "https://github.com/coolcoala/clash-verge-rev-lite/releases/latest/download/Koala.Clash.x86_64.rpm" }
                  ]
                },
                {
                  title: "Импортируйте подписку",
                  desc: "Вставьте ссылку подписки в разделе «Профили».",
                  buttons: [{ label: "Открыть в Koala Clash", href: `koala-clash://install-config?url=${encSub}`, primary: true }]
                },
                {
                  title: "Запустите VPN",
                  desc: "Активируйте профиль и выберите подходящий узел."
                }
              ]
            }
          ]
        },
        {
          id: "tv",
          label: "TV",
          apps: [
            {
              name: "Happ TV",
              recommended: true,
              steps: [
                {
                  title: "Установите Happ на TV",
                  desc: "Скачайте Happ в магазине приложений телевизора или приставки.",
                  buttons: [
                    { label: "Apple TV", href: "https://apps.apple.com/us/app/happ-proxy-utility-for-tv/id6748297274" },
                    { label: "Android TV", href: "https://play.google.com/store/apps/details?id=com.happproxy" },
                    { label: "APK", href: "https://github.com/Happ-proxy/happ-android/releases/latest/download/Happ.apk" }
                  ]
                },
                {
                  title: "Передайте с телефона",
                  desc: "В Happ на TV выберите «Добавить с телефона» и отсканируйте код на экране из мобильного Happ.",
                  buttons: [{ label: "Инструкция Happ TV", href: "https://www.happ.su/main/ru/faq/android-tv" }]
                },
                {
                  title: "Включите VPN",
                  desc: "Выберите сервер пультом и подключитесь."
                }
              ]
            },
            {
              name: "vpn4tv",
              steps: [
                {
                  title: "Установите vpn4tv",
                  desc: "Клиент для Android TV и SberBox.",
                  buttons: [
                    { label: "Google Play", href: "https://play.google.com/store/apps/details?id=com.vpn4tv.hiddify" },
                    { label: "Скачать APK", href: "https://vpn4tv.com/download/vpn4tv.apk" }
                  ]
                },
                {
                  title: "Добавьте ссылку",
                  desc: "Передайте скопированную ссылку подписки по инструкции.",
                  buttons: [
                    { label: "Инструкция", href: "https://vpn4tv.com/quick-guide.html" },
                    { label: "SberBox", href: "https://vpn4tv.com/sber.html" }
                  ]
                },
                {
                  title: "Подключитесь",
                  desc: "Выберите локацию и запустите соединение."
                }
              ]
            }
          ]
        }
      ];
    }

    /* ---------- State & Rendering ---------- */
    const detectedPlat = detectPlatform();
    let activePlatId = detectedPlat;
    let activeAppIdx = 0;
    let currentUserName = "__BRAND_TITLE__";
    let modalCopyValue = SUB_URL;

    function openQrModal(title, value, desc) {
      document.getElementById("qrModalTitle").textContent = title;
      document.getElementById("qrModalDesc").textContent = desc || "Отсканируйте QR-код в приложении";
      const box = document.getElementById("qrModalSvg");
      try {
        box.innerHTML = QR.toSvg(value);
      } catch (_) {
        box.textContent = "Не удалось построить QR-код";
      }
      modalCopyValue = value;
      document.getElementById("qrModal").classList.add("open");
    }

    function closeQrModal() {
      document.getElementById("qrModal").classList.remove("open");
    }

    function renderGuides() {
      const platforms = buildPlatforms(SUB_URL, currentUserName);
      const tabsEl = document.getElementById("platformTabs");
      const pillsEl = document.getElementById("appPills");
      const stepsEl = document.getElementById("stepsGrid");
      document.getElementById("platformHint").textContent = `Определено: ${PLAT_NAMES[detectedPlat] || detectedPlat}`;

      tabsEl.innerHTML = "";
      platforms.forEach((p) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "seg-btn" + (p.id === activePlatId ? " active" : "");
        btn.setAttribute("role", "tab");
        btn.setAttribute("aria-selected", String(p.id === activePlatId));
        if (p.id === detectedPlat) {
          const dot = document.createElement("span");
          dot.className = "seg-dot";
          dot.setAttribute("aria-hidden", "true");
          btn.appendChild(dot);
        }
        btn.appendChild(document.createTextNode(p.label));
        btn.addEventListener("click", () => {
          activePlatId = p.id;
          activeAppIdx = 0;
          renderGuides();
        });
        tabsEl.appendChild(btn);
      });

      const currentPlat = platforms.find((p) => p.id === activePlatId) || platforms[0];
      if (activeAppIdx >= currentPlat.apps.length) activeAppIdx = 0;

      pillsEl.innerHTML = "";
      currentPlat.apps.forEach((app, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "app-tab" + (idx === activeAppIdx ? " active" : "");
        btn.textContent = app.recommended ? `${app.name} · рекомендуем` : app.name;
        btn.addEventListener("click", () => {
          activeAppIdx = idx;
          renderGuides();
        });
        pillsEl.appendChild(btn);
      });

      const currentApp = currentPlat.apps[activeAppIdx];
      stepsEl.innerHTML = "";
      currentApp.steps.forEach((st, idx) => {
        const col = document.createElement("div");
        col.className = "step-col";

        const head = document.createElement("div");
        head.className = "step-head";

        const num = document.createElement("span");
        num.className = "step-idx";
        num.textContent = String(idx + 1);
        head.appendChild(num);

        const h = document.createElement("h3");
        h.className = "step-title";
        h.textContent = st.title;
        head.appendChild(h);
        col.appendChild(head);

        const p = document.createElement("p");
        p.className = "step-desc";
        p.textContent = st.desc;
        col.appendChild(p);

        if (st.buttons && st.buttons.length) {
          const links = document.createElement("div");
          links.className = "step-links";
          st.buttons.forEach((b) => {
            const a = document.createElement("a");
            a.className = "step-link" + (b.primary ? " primary" : "");
            a.href = b.href;
            if (/^https?:\/\//i.test(b.href)) {
              a.target = "_blank";
              a.rel = "noopener noreferrer";
            }
            a.textContent = b.label;
            links.appendChild(a);
          });
          col.appendChild(links);
        }
        stepsEl.appendChild(col);
      });

      const primaryBtn = document.getElementById("primaryImportBtn");
      const primaryLabel = document.getElementById("primaryImportLabel");
      if (detectedPlat === "linux") {
        primaryBtn.href = `flclashx://install-config?url=${encodeURIComponent(SUB_URL)}`;
        primaryLabel.textContent = "Открыть в FlClashX";
      } else {
        primaryBtn.href = `happ://add/${SUB_URL}`;
        primaryLabel.textContent = "Добавить в Happ";
      }
    }

    function renderKeys(entries) {
      const grid = document.getElementById("keysGrid");
      const countEl = document.getElementById("keysCount");
      grid.innerHTML = "";

      if (!entries.length) {
        countEl.textContent = "0 профилей";
        const empty = document.createElement("div");
        empty.className = "empty-state";
        empty.textContent = "Активных серверов в подписке пока нет. Напишите в поддержку, если это ошибка.";
        grid.appendChild(empty);
        return;
      }

      const word = entries.length === 1 ? "профиль" : (entries.length >= 2 && entries.length <= 4 ? "профиля" : "профилей");
      countEl.textContent = `${entries.length} ${word}`;

      entries.forEach((item) => {
        const row = document.createElement("div");
        row.className = "key-row" + (item.isCascade ? " is-cascade" : (item.isFailover ? " is-failover" : ""));

        const main = document.createElement("div");
        main.className = "key-main";

        const name = document.createElement("span");
        name.className = "key-name";
        name.textContent = item.label;
        main.appendChild(name);

        const sub = document.createElement("span");
        sub.className = "key-sub";

        if (item.isCascade) {
          const cBadge = document.createElement("span");
          cBadge.className = "proto-pill cascade";
          cBadge.textContent = "Каскад";
          sub.appendChild(cBadge);
        } else if (item.isFailover) {
          const fBadge = document.createElement("span");
          fBadge.className = "proto-pill failover";
          fBadge.textContent = "Резерв";
          sub.appendChild(fBadge);
        }

        const badge = document.createElement("span");
        badge.className = "proto-pill" + (item.badgeCls ? " " + item.badgeCls : "");
        badge.textContent = item.proto;
        sub.appendChild(badge);

        if (item.hostPort) {
          const hp = document.createElement("span");
          hp.className = "key-host";
          hp.textContent = item.hostPort;
          sub.appendChild(hp);
        }
        main.appendChild(sub);
        row.appendChild(main);

        const actions = document.createElement("div");
        actions.className = "key-actions";

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "row-btn";
        copyBtn.title = "Скопировать ключ";
        copyBtn.setAttribute("aria-label", `Скопировать ключ ${item.label}`);
        copyBtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg><span class="row-btn-label">Копировать</span>';
        copyBtn.addEventListener("click", () => copyText(item.uri, `Ключ «${item.label}» скопирован`));
        actions.appendChild(copyBtn);

        const qrBtn = document.createElement("button");
        qrBtn.type = "button";
        qrBtn.className = "row-btn";
        qrBtn.title = "Показать QR-код";
        qrBtn.setAttribute("aria-label", `QR-код ключа ${item.label}`);
        qrBtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM20 14v3h-3M14 20h6v-3"/></svg><span class="row-btn-label">QR</span>';
        qrBtn.addEventListener("click", () => openQrModal(item.label, item.uri, `Профиль ${item.proto} · отсканируйте в клиенте`));
        actions.appendChild(qrBtn);

        row.appendChild(actions);
        grid.appendChild(row);
      });
    }

    async function loadSubscription() {
      const notice = document.getElementById("errorNotice");
      notice.classList.remove("show");
      try {
        const resp = await fetch(RAW_URL, { cache: "no-store", headers: { Accept: "text/plain" } });
        if (!resp.ok) throw new Error("HTTP " + resp.status);

        const titleHdr = resp.headers.get("profile-title") || "";
        const userinfoHdr = resp.headers.get("subscription-userinfo") || "";
        const hwidHdr = resp.headers.get("hwid-limit") || "";
        const intervalHdr = resp.headers.get("profile-update-interval") || "";

        currentUserName = parseTitle(titleHdr);
        document.getElementById("clientName").textContent = currentUserName;
        document.title = `${currentUserName} — __BRAND_TITLE__`;

        const ui = parseUserInfo(userinfoHdr);
        const nowSec = Math.floor(Date.now() / 1000);
        const pill = document.getElementById("statusPill");
        const statusText = document.getElementById("statusText");
        pill.className = "status-badge";

        if (ui.expire > 0) {
          const daysLeft = Math.ceil((ui.expire - nowSec) / 86400);
          document.getElementById("expireVal").textContent = formatDateRu(ui.expire);
          if (daysLeft < 0) {
            document.getElementById("expireSub").textContent = "Срок истёк";
            pill.classList.add("err");
            statusText.textContent = "Истекла";
          } else if (daysLeft <= 7) {
            document.getElementById("expireSub").textContent = `Осталось ${daysLeft}\u00a0дн.`;
            pill.classList.add("warn");
            statusText.textContent = "Скоро истечёт";
          } else {
            document.getElementById("expireSub").textContent = `Осталось ${daysLeft}\u00a0дн.`;
            statusText.textContent = "Активна";
          }
        } else {
          document.getElementById("expireVal").textContent = "Бессрочно";
          document.getElementById("expireSub").textContent = "Без ограничения срока";
          statusText.textContent = "Активна";
        }

        const maxDev = Number(hwidHdr) || 0;
        document.getElementById("devicesVal").textContent = maxDev > 0 ? `до ${maxDev}` : "Без лимита";
        document.getElementById("intervalMeta").textContent = intervalHdr
          ? `автообновление: ${intervalHdr}\u00a0ч`
          : "автообновление включено";

        const used = ui.upload + ui.download;
        const bar = document.getElementById("trafficBar");
        const fill = document.getElementById("trafficBarFill");
        if (ui.total > 0) {
          document.getElementById("trafficVal").textContent = formatBytes(used);
          document.getElementById("trafficSub").textContent = `из ${formatBytes(ui.total)}`;
          const pct = Math.min(100, Math.round((used / ui.total) * 100));
          bar.style.display = "block";
          fill.style.width = pct + "%";
        } else {
          document.getElementById("trafficVal").textContent = used > 0 ? formatBytes(used) : "Без лимита";
          document.getElementById("trafficSub").textContent = used > 0 ? "Без ограничения объёма" : "Неограниченный трафик";
          bar.style.display = "none";
        }

        const rawText = (await resp.text()).trim();
        let decoded = rawText;
        if (rawText && !rawText.includes("://")) {
          try { decoded = decodeBase64Utf8(rawText); } catch (_) {}
        }
        const lines = decoded
          .split(/\r?\n/)
          .map((l) => l.trim())
          .filter((l) => /^[a-z0-9+.-]+:\/\//i.test(l));
        const entries = lines.map((line, i) => parseProxyUri(line, i));

        const word = entries.length === 1 ? "профиль" : (entries.length >= 2 && entries.length <= 4 ? "профиля" : "профилей");
        const metaParts = [window.location.host, `${entries.length}\u00a0${word}`];
        if (intervalHdr) metaParts.push(`обновление ${intervalHdr}\u00a0ч`);
        document.getElementById("identityMeta").textContent = metaParts.join(" · ");

        renderKeys(entries);
        renderGuides();
      } catch (_) {
        document.getElementById("clientName").textContent = "__BRAND_TITLE__";
        document.getElementById("identityMeta").textContent = window.location.host;
        document.getElementById("expireVal").textContent = "—";
        document.getElementById("expireSub").textContent = "Нет данных";
        document.getElementById("devicesVal").textContent = "—";
        document.getElementById("trafficVal").textContent = "—";
        document.getElementById("keysCount").textContent = "Не загружено";
        notice.classList.add("show");
      }
    }

    /* ---------- Init ---------- */
    document.getElementById("brandHost").textContent = window.location.host;
    document.getElementById("subUrlText").textContent = SUB_URL;
    try {
      document.getElementById("desktopQrFrame").innerHTML = QR.toSvg(SUB_URL);
    } catch (_) {}

    document.getElementById("copySubBtn").addEventListener("click", () => copyText(SUB_URL, "Ссылка подписки скопирована"));
    document.getElementById("urlBox").addEventListener("click", () => copyText(SUB_URL, "Ссылка подписки скопирована"));
    document.getElementById("urlBox").addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); copyText(SUB_URL, "Ссылка подписки скопирована"); }
    });
    document.getElementById("mobileQrBtn").addEventListener("click", () => openQrModal("QR-код подписки", SUB_URL, "Отсканируйте в Happ или другом VPN-клиенте"));
    document.getElementById("desktopQrFrame").addEventListener("click", () => openQrModal("QR-код подписки", SUB_URL, "Отсканируйте в Happ или другом VPN-клиенте"));
    document.getElementById("desktopQrFrame").addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openQrModal("QR-код подписки", SUB_URL, "Отсканируйте в Happ или другом VPN-клиенте"); }
    });
    document.getElementById("qrModalClose").addEventListener("click", closeQrModal);
    document.getElementById("qrModal").addEventListener("click", (e) => { if (e.target.id === "qrModal") closeQrModal(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeQrModal(); });
    document.getElementById("qrModalCopy").addEventListener("click", () => copyText(modalCopyValue, "Скопировано в буфер"));
    document.getElementById("retryBtn").addEventListener("click", loadSubscription);

    renderGuides();
    loadSubscription();
  })();
  </script>
</body>
</html>
"""
