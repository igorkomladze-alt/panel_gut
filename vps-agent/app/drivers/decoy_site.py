from __future__ import annotations

import hashlib
import html
import re


DECOY_PRESETS: list[dict[str, str]] = [
    {"id": "random", "title": "Случайный (автовыбор под домен)"},
    {"id": "cloud-platform", "title": "Облачная платформа / Аналитика"},
    {"id": "design-studio", "title": "Архитектурная и дизайн-студия"},
    {"id": "logistics-hub", "title": "Логистика и грузоперевозки"},
    {"id": "dev-journal", "title": "Инженерный блог / Документация"},
    {"id": "status-page", "title": "Страница статуса сервисов"},
    {"id": "custom", "title": "Свой HTML (загруженный вручную)"},
]

_REAL_PRESETS = ("cloud-platform", "design-studio", "logistics-hub", "dev-journal", "status-page")


def _brand_from_domain(domain: str) -> tuple[str, str]:
    """Derive a clean, realistic company/product name and contact email from a domain."""
    clean = (domain or "").strip().lower().rstrip(".")
    if not clean or clean == "_":
        return "Northline Telemetry", "hello@northline.example"

    parts = [p for p in clean.split(".") if p]
    if len(parts) >= 3 and parts[0] in {"www", "ru", "eu", "us", "app", "api", "m", "edge", "cdn", "nl", "de", "fi"}:
        core = parts[1]
        root_domain = ".".join(parts[1:])
    elif len(parts) >= 2:
        core = parts[0]
        root_domain = clean
    else:
        core = parts[0]
        root_domain = clean

    words = [w for w in re.split(r"[-_]+", core) if w]
    brand = " ".join(w.capitalize() for w in words) if words else "Northline"
    return brand, f"hello@{root_domain}"


def _render_favicon_svg(brand: str) -> str:
    letter = html.escape((brand[:1] or "N").upper())
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#0f172a"/><stop offset="100%" stop-color="#334155"/>'
        "</linearGradient></defs>"
        '<rect width="64" height="64" rx="16" fill="url(#g)"/>'
        f'<text x="32" y="42" text-anchor="middle" fill="#f8fafc" '
        'font-family="system-ui,-apple-system,sans-serif" font-size="30" font-weight="700">'
        f"{letter}</text></svg>\n"
    )


def _render_robots_txt() -> str:
    return "User-agent: *\nAllow: /\n"


def _render_cloud_platform_html(brand: str, email: str, domain: str) -> str:
    b = html.escape(brand)
    e = html.escape(email)
    d = html.escape(domain or "cloud.local")
    initial = html.escape((brand[:1] or "N").upper())

    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{b} — Платформа наблюдаемости и аналитики веб-сервисов</title>
  <meta name="description" content="{b} — облачная платформа для мониторинга API, журналов событий и SLA веб-приложений.">
  <link rel="icon" type="image/svg+xml" href="/favicon.svg">
  <style>
    :root {{
      --bg: #fafafa;
      --surface: #ffffff;
      --surface-2: #f4f4f5;
      --ink: #09090b;
      --muted: #52525b;
      --line: #e4e4e7;
      --accent: #0f172a;
      --accent-soft: #eef2ff;
      --accent-ink: #3730a3;
      --ok: #059669;
    }}
    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
      background:
        radial-gradient(1200px 480px at 50% -120px, rgba(99, 102, 241, 0.08), transparent 70%),
        var(--bg);
      color: var(--ink);
      line-height: 1.55;
      -webkit-font-smoothing: antialiased;
    }}
    a {{ color: inherit; text-decoration: none; }}
    .wrap {{ max-width: 1120px; margin: 0 auto; padding: 0 24px; }}
    header {{
      position: sticky;
      top: 0;
      z-index: 30;
      backdrop-filter: blur(12px);
      background: rgba(250, 250, 250, 0.85);
      border-bottom: 1px solid var(--line);
    }}
    .nav {{
      height: 64px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 20px;
    }}
    .brand {{
      display: inline-flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      font-size: 15px;
      letter-spacing: -0.02em;
    }}
    .logo {{
      width: 30px;
      height: 30px;
      border-radius: 9px;
      background: linear-gradient(135deg, #09090b, #3f3f46);
      color: #fff;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 14px;
      font-weight: 700;
    }}
    .nav-links {{
      display: flex;
      gap: 24px;
      font-size: 14px;
      color: var(--muted);
    }}
    .nav-links a:hover {{ color: var(--ink); }}
    .nav-cta {{
      display: flex;
      gap: 10px;
      align-items: center;
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      padding: 9px 16px;
      border-radius: 10px;
      font-size: 13px;
      font-weight: 600;
      border: 1px solid var(--line);
      background: var(--surface);
      color: var(--ink);
      cursor: pointer;
      transition: all .15s ease;
    }}
    .btn:hover {{ background: var(--surface-2); }}
    .btn-primary {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .btn-primary:hover {{ background: #1e293b; }}

    .hero {{
      padding: 84px 0 48px;
      text-align: center;
    }}
    .pill {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 6px 14px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: var(--surface);
      font-size: 12px;
      font-weight: 500;
      color: var(--muted);
      box-shadow: 0 1px 2px rgba(0, 0, 0, 0.03);
    }}
    .dot {{
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--ok);
    }}
    h1 {{
      margin: 22px auto 16px;
      max-width: 760px;
      font-size: clamp(34px, 5vw, 54px);
      line-height: 1.08;
      letter-spacing: -0.035em;
      font-weight: 750;
    }}
    .lead {{
      margin: 0 auto 28px;
      max-width: 600px;
      font-size: 17px;
      color: var(--muted);
    }}
    .hero-actions {{
      display: flex;
      justify-content: center;
      flex-wrap: wrap;
      gap: 12px;
    }}

    .preview {{
      margin: 44px auto 0;
      border: 1px solid var(--line);
      border-radius: 18px;
      background: var(--surface);
      box-shadow: 0 24px 60px -28px rgba(15, 23, 42, 0.18);
      overflow: hidden;
      text-align: left;
    }}
    .preview-bar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 12px 18px;
      border-bottom: 1px solid var(--line);
      background: #fcfcfd;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .lights {{ display: flex; gap: 6px; }}
    .lights span {{ width: 10px; height: 10px; border-radius: 50%; background: #e4e4e7; }}
    .tabs {{ display: flex; gap: 6px; }}
    .tab {{
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      border: 1px solid transparent;
      background: transparent;
      color: var(--muted);
      cursor: pointer;
    }}
    .tab.active {{
      background: var(--surface-2);
      border-color: var(--line);
      color: var(--ink);
    }}
    .preview-body {{
      padding: 22px;
      display: grid;
      grid-template-columns: 1.2fr 1fr;
      gap: 20px;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 12px;
      margin-bottom: 16px;
    }}
    .kpi {{
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 12px 14px;
      background: var(--bg);
    }}
    .kpi label {{ font-size: 11px; color: var(--muted); display: block; }}
    .kpi strong {{ font-size: 20px; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }}
    .bars {{
      display: flex;
      align-items: flex-end;
      gap: 4px;
      height: 84px;
      padding: 12px;
      border: 1px solid var(--line);
      border-radius: 12px;
      background: var(--bg);
    }}
    .bars span {{
      flex: 1;
      border-radius: 4px 4px 2px 2px;
      background: linear-gradient(180deg, #4f46e5, #818cf8);
      opacity: .85;
    }}
    .code {{
      margin: 0;
      padding: 16px;
      border-radius: 12px;
      background: #0f172a;
      color: #e2e8f0;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      line-height: 1.6;
      overflow-x: auto;
    }}

    section {{ padding: 64px 0; }}
    .sec-head {{ margin-bottom: 28px; }}
    .sec-head h2 {{
      margin: 0 0 8px;
      font-size: 28px;
      letter-spacing: -0.03em;
    }}
    .sec-head p {{ margin: 0; color: var(--muted); max-width: 560px; font-size: 15px; }}

    .bento {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 16px;
    }}
    .card {{
      border: 1px solid var(--line);
      border-radius: 16px;
      background: var(--surface);
      padding: 22px;
      transition: border-color .15s ease, transform .15s ease;
    }}
    .card:hover {{ border-color: #d4d4d8; transform: translateY(-1px); }}
    .card-wide {{ grid-column: span 2; }}
    .tag {{
      display: inline-block;
      padding: 3px 9px;
      border-radius: 6px;
      background: var(--accent-soft);
      color: var(--accent-ink);
      font-size: 11px;
      font-weight: 600;
      margin-bottom: 12px;
    }}
    .card h3 {{ margin: 0 0 8px; font-size: 17px; letter-spacing: -0.015em; }}
    .card p {{ margin: 0; font-size: 14px; color: var(--muted); }}

    .pricing {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 16px;
    }}
    .price-card {{
      border: 1px solid var(--line);
      border-radius: 16px;
      background: var(--surface);
      padding: 24px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .price-card.featured {{
      border-color: var(--accent);
      box-shadow: 0 14px 36px -20px rgba(15, 23, 42, 0.25);
    }}
    .price {{ font-size: 32px; font-weight: 750; letter-spacing: -0.03em; margin: 12px 0; }}
    .price small {{ font-size: 13px; font-weight: 500; color: var(--muted); }}
    .list {{ list-style: none; padding: 0; margin: 14px 0 22px; font-size: 13px; color: var(--muted); }}
    .list li {{ padding: 5px 0; }}
    .list li::before {{ content: "✓ "; color: var(--ok); font-weight: 700; }}

    .contact-box {{
      border: 1px solid var(--line);
      border-radius: 18px;
      background: var(--surface);
      padding: 28px;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 24px;
      align-items: center;
    }}
    .form-row {{ display: flex; gap: 10px; flex-wrap: wrap; }}
    input[type="email"] {{
      flex: 1;
      min-width: 220px;
      padding: 10px 14px;
      border-radius: 10px;
      border: 1px solid var(--line);
      font-size: 14px;
      background: var(--bg);
      color: var(--ink);
    }}
    .form-msg {{ margin-top: 10px; font-size: 13px; color: var(--ok); min-height: 20px; }}

    footer {{
      border-top: 1px solid var(--line);
      padding: 32px 0 48px;
      font-size: 13px;
      color: var(--muted);
    }}
    .foot {{
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 16px;
    }}
    @media (max-width: 860px) {{
      .nav-links {{ display: none; }}
      .preview-body, .bento, .pricing, .contact-box {{ grid-template-columns: 1fr; }}
      .card-wide {{ grid-column: span 1; }}
    }}
  </style>
</head>
<body>
  <header>
    <div class="wrap nav">
      <a href="#" class="brand">
        <span class="logo">{initial}</span>
        <span>{b}</span>
      </a>
      <nav class="nav-links">
        <a href="#features">Возможности</a>
        <a href="#api">Интеграция</a>
        <a href="#pricing">Тарифы</a>
        <a href="#contact">Контакты</a>
      </nav>
      <div class="nav-cta">
        <a href="#contact" class="btn">Документация</a>
        <a href="#contact" class="btn btn-primary">Запросить доступ</a>
      </div>
    </div>
  </header>

  <main class="wrap">
    <section class="hero">
      <span class="pill"><span class="dot"></span>Релиз 2.4 · Все регионы работают штатно (99.98% SLA)</span>
      <h1>Наблюдаемость и контроль задержек для современных веб-сервисов</h1>
      <p class="lead">
        {b} собирает метрики HTTP-эндпоинтов, TLS-сертификатов и фоновых очередей в единой
        панели с уведомлениями о деградации за секунды.
      </p>
      <div class="hero-actions">
        <a href="#contact" class="btn btn-primary">Подключить проект →</a>
        <a href="#api" class="btn">Посмотреть API</a>
      </div>

      <div class="preview" id="api">
        <div class="preview-bar">
          <div class="lights"><span></span><span></span><span></span></div>
          <div class="tabs" role="tablist">
            <button class="tab active" type="button" data-tab="metrics">Метрики API</button>
            <button class="tab" type="button" data-tab="alerts">Вебхуки и алерты</button>
            <button class="tab" type="button" data-tab="sdk">HTTP SDK</button>
          </div>
          <span style="font-size:12px;color:var(--muted);font-family:ui-monospace,monospace;">{d}</span>
        </div>
        <div class="preview-body">
          <div>
            <div class="kpi-grid">
              <div class="kpi"><label>Средний P95</label><strong>42 мс</strong></div>
              <div class="kpi"><label>Аптайм 30д</label><strong>99.98%</strong></div>
              <div class="kpi"><label>Проверок / ч</label><strong>14 820</strong></div>
            </div>
            <div class="bars" aria-hidden="true">
              <span style="height:46%"></span><span style="height:54%"></span><span style="height:42%"></span>
              <span style="height:68%"></span><span style="height:58%"></span><span style="height:49%"></span>
              <span style="height:62%"></span><span style="height:74%"></span><span style="height:52%"></span>
              <span style="height:44%"></span><span style="height:59%"></span><span style="height:63%"></span>
              <span style="height:48%"></span><span style="height:51%"></span><span style="height:45%"></span>
              <span style="height:57%"></span>
            </div>
          </div>
          <pre class="code" id="code-pane">curl -s https://{d}/api/v1/checks \\
  -H "Authorization: Bearer $TOKEN"

{{
  "region": "eu-west",
  "p95_ms": 42,
  "tls_days_left": 84,
  "status": "healthy"
}}</pre>
        </div>
      </div>
    </section>

    <section id="features">
      <div class="sec-head">
        <h2>Сделано для команд разработки и эксплуатации</h2>
        <p>Никакого лишнего шума — только точные метрики доступности, контроль сертификатов и быстрый поиск причин сбоев.</p>
      </div>
      <div class="bento">
        <div class="card card-wide">
          <span class="tag">Synthetic Probes</span>
          <h3>Синтетические проверки из 6 точек присутствия</h3>
          <p>Отслеживайте DNS-разрешение, TLS-рукопожатие, TTFB и время полной загрузки каждые 30 секунд с детализацией по регионам.</p>
        </div>
        <div class="card">
          <span class="tag">TLS Watch</span>
          <h3>Контроль сертификатов</h3>
          <p>Автоматические напоминания за 14 и 3 дня до истечения срока действия цепочки TLS.</p>
        </div>
        <div class="card">
          <span class="tag">Logs</span>
          <h3>Сжатые журналы событий</h3>
          <p>Хранение структурированных JSON-событий до 90 дней с мгновенной фильтрацией по статусам.</p>
        </div>
        <div class="card card-wide">
          <span class="tag">Integrations</span>
          <h3>Готовые вебхуки для Slack, Telegram и PagerDuty</h3>
          <p>Настраивайте правила эскалации без кода: группируйте повторяющиеся инциденты и отправляйте только подтверждённые сбои.</p>
        </div>
      </div>
    </section>

    <section id="pricing">
      <div class="sec-head">
        <h2>Прозрачные тарифы</h2>
        <p>Начните с бесплатного тестового контура и масштабируйте проверки по мере роста нагрузки.</p>
      </div>
      <div class="pricing">
        <div class="price-card">
          <div>
            <h3>Starter</h3>
            <div class="price">0 ₽ <small>/ мес</small></div>
            <ul class="list">
              <li>До 10 HTTP-проверок</li>
              <li>Интервал опроса 5 минут</li>
              <li>Хранение метрик 14 дней</li>
            </ul>
          </div>
          <a href="#contact" class="btn">Начать</a>
        </div>
        <div class="price-card featured">
          <div>
            <h3>Team</h3>
            <div class="price">2 900 ₽ <small>/ мес</small></div>
            <ul class="list">
              <li>До 150 проверок из 6 регионов</li>
              <li>Интервал 30 секунд + TLS Watch</li>
              <li>Вебхуки и экспорт в Prometheus</li>
            </ul>
          </div>
          <a href="#contact" class="btn btn-primary">Выбрать Team</a>
        </div>
        <div class="price-card">
          <div>
            <h3>Enterprise</h3>
            <div class="price">По запросу</div>
            <ul class="list">
              <li>Выделенные воркеры и SLA 99.99%</li>
              <li>SSO / SAML и аудит доступа</li>
              <li>Персональная поддержка 24/7</li>
            </ul>
          </div>
          <a href="#contact" class="btn">Связаться</a>
        </div>
      </div>
    </section>

    <section id="contact">
      <div class="contact-box">
        <div>
          <h2 style="margin:0 0 8px;font-size:24px;letter-spacing:-0.025em;">Получить доступ к песочнице</h2>
          <p style="margin:0;color:var(--muted);font-size:14px;">
            Оставьте рабочий email — пришлём приглашение и тестовый API-ключ. Также можно написать напрямую на <a href="mailto:{e}" style="text-decoration:underline;">{e}</a>.
          </p>
        </div>
        <form id="demo-form">
          <div class="form-row">
            <input type="email" required placeholder="team@company.ru" aria-label="Рабочий email">
            <button type="submit" class="btn btn-primary">Запросить</button>
          </div>
          <div class="form-msg" id="form-msg"></div>
        </form>
      </div>
    </section>
  </main>

  <footer>
    <div class="wrap foot">
      <span>© 2026 {b}. Все права защищены.</span>
      <span>Статус: 99.98% · Контакт: {e}</span>
    </div>
  </footer>

  <script>
    (function () {{
      var snippets = {{
        metrics: 'curl -s https://{d}/api/v1/checks \\\\\\n  -H "Authorization: Bearer $TOKEN"\\n\\n{{\\n  "region": "eu-west",\\n  "p95_ms": 42,\\n  "tls_days_left": 84,\\n  "status": "healthy"\\n}}',
        alerts: 'POST /webhooks/incidents\\nContent-Type: application/json\\n\\n{{\\n  "service": "checkout-api",\\n  "severity": "warning",\\n  "latency_ms": 480,\\n  "resolved": true\\n}}',
        sdk: 'import {{ Monitor }} from "@{d.split(".")[0]}/sdk";\\n\\nconst mon = new Monitor({{ region: "eu-west" }});\\nawait mon.track("orders.sync", {{ timeoutMs: 2500 }});'
      }};
      var pane = document.getElementById("code-pane");
      document.querySelectorAll(".tab").forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          document.querySelectorAll(".tab").forEach(function (b) {{ b.classList.remove("active"); }});
          btn.classList.add("active");
          var key = btn.getAttribute("data-tab");
          if (pane && snippets[key]) pane.textContent = snippets[key];
        }});
      }});
      var form = document.getElementById("demo-form");
      var msg = document.getElementById("form-msg");
      if (form && msg) {{
        form.addEventListener("submit", function (ev) {{
          ev.preventDefault();
          msg.textContent = "Заявка принята. Приглашение будет отправлено на указанную почту.";
          form.reset();
        }});
      }}
    }})();
  </script>
</body>
</html>
"""


def _render_status_page_html(brand: str, email: str, domain: str) -> str:
    b = html.escape(brand)
    e = html.escape(email)
    d = html.escape(domain or "status.local")
    bars = "".join('<span class="u"></span>' for _ in range(45))
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{b} Status</title>
  <link rel="icon" type="image/svg+xml" href="/favicon.svg">
  <style>
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Inter",sans-serif; background:#fafafa; color:#09090b; }}
    .wrap {{ max-width:780px; margin:0 auto; padding:48px 20px; }}
    .banner {{ background:#ecfdf5; border:1px solid #a7f3d0; color:#065f46; padding:16px 20px; border-radius:14px; font-weight:600; display:flex; justify-content:space-between; }}
    .card {{ background:#fff; border:1px solid #e4e4e7; border-radius:14px; padding:18px 20px; margin-top:16px; }}
    .row {{ display:flex; justify-content:space-between; font-size:14px; font-weight:600; margin-bottom:10px; }}
    .ok {{ color:#059669; font-size:13px; }}
    .strip {{ display:flex; gap:3px; height:24px; }}
    .u {{ flex:1; background:#10b981; border-radius:3px; opacity:.85; }}
    footer {{ margin-top:36px; font-size:12px; color:#71717a; display:flex; justify-content:space-between; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1 style="margin:0 0 6px;font-size:24px;letter-spacing:-0.02em;">{b} System Status</h1>
    <p style="margin:0 0 24px;font-size:14px;color:#52525b;">Live service availability mirror for {d}</p>
    <div class="banner"><span>All Systems Operational</span><span>99.98% uptime</span></div>
    <div class="card"><div class="row"><span>Public Web &amp; CDN</span><span class="ok">Operational</span></div><div class="strip">{bars}</div></div>
    <div class="card"><div class="row"><span>API Ingestion Pipeline</span><span class="ok">Operational</span></div><div class="strip">{bars}</div></div>
    <div class="card"><div class="row"><span>Webhook Delivery</span><span class="ok">Operational</span></div><div class="strip">{bars}</div></div>
    <footer><span>© 2026 {b}</span><span>Support: {e}</span></footer>
  </div>
</body>
</html>
"""


def _render_design_studio_html(brand: str, email: str, domain: str) -> str:
    b = html.escape(brand)
    e = html.escape(email)
    d = html.escape(domain or "studio.local")
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{b} Studio — Архитектура и интерьерные пространства</title>
  <link rel="icon" type="image/svg+xml" href="/favicon.svg">
  <style>
    body {{ margin:0; font-family: Georgia, "Times New Roman", serif; background:#f7f5f0; color:#1c1917; line-height:1.6; }}
    .sans {{ font-family:-apple-system,BlinkMacSystemFont,"Inter",sans-serif; }}
    .wrap {{ max-width:1060px; margin:0 auto; padding:0 24px; }}
    header {{ border-bottom:1px solid #e7e5e4; padding:20px 0; }}
    .nav {{ display:flex; justify-content:space-between; align-items:center; gap:16px; }}
    .hero {{ padding:84px 0 56px; }}
    h1 {{ font-size:clamp(34px,5vw,56px); font-weight:400; letter-spacing:-0.02em; margin:0 0 18px; max-width:740px; line-height:1.1; }}
    .grid {{ display:grid; grid-template-columns:repeat(3,1fr); gap:20px; padding-bottom:64px; }}
    .card {{ background:#fff; border:1px solid #e7e5e4; border-radius:12px; padding:24px; }}
    .num {{ font-size:12px; color:#78716c; letter-spacing:.08em; text-transform:uppercase; }}
    .card h3 {{ margin:10px 0 8px; font-weight:500; font-size:20px; }}
    .card p {{ margin:0; font-size:14px; color:#57534e; }}
    footer {{ border-top:1px solid #e7e5e4; padding:28px 0 44px; font-size:13px; color:#78716c; display:flex; justify-content:space-between; flex-wrap:wrap; gap:12px; }}
    @media (max-width:820px) {{ .grid {{ grid-template-columns:1fr; }} }}
  </style>
</head>
<body>
  <header><div class="wrap nav"><strong class="sans" style="letter-spacing:.08em;text-transform:uppercase;font-size:13px;">{b} Studio</strong><span class="sans" style="font-size:13px;color:#78716c;">{d} · {e}</span></div></header>
  <main class="wrap">
    <section class="hero">
      <div class="sans num">Архитектура · Свет · Материалы</div>
      <h1>Проектируем спокойные жилые и общественные пространства</h1>
      <p class="sans" style="max-width:560px;color:#57534e;font-size:16px;">{b} Studio сопровождает проекты от концепции и чертежей до авторского надзора и подбора натуральных материалов.</p>
    </section>
    <section class="grid">
      <article class="card"><div class="sans num">01 / Интерьеры</div><h3>Частные резиденции</h3><p class="sans">Функциональная планировка, тёплый камень, дерево и сценарное освещение без визуального шума.</p></article>
      <article class="card"><div class="sans num">02 / Офисы</div><h3>Камерные рабочие пространства</h3><p class="sans">Акустический комфорт, модульные переговорные и долговечная мебель на заказ.</p></article>
      <article class="card"><div class="sans num">03 / Надзор</div><h3>Комплектация под ключ</h3><p class="sans">Сметный контроль, график поставок и проверка каждого узла на объекте.</p></article>
    </section>
    <footer class="sans"><span>© 2026 {b} Studio</span><span>Запросы на проекты: {e}</span></footer>
  </main>
</body>
</html>
"""


def _render_logistics_hub_html(brand: str, email: str, domain: str) -> str:
    b = html.escape(brand)
    e = html.escape(email)
    d = html.escape(domain or "cargo.local")
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{b} Logistics — Складская и магистральная логистика</title>
  <link rel="icon" type="image/svg+xml" href="/favicon.svg">
  <style>
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Inter",sans-serif; background:#f8fafc; color:#0f172a; }}
    .wrap {{ max-width:1080px; margin:0 auto; padding:0 24px; }}
    header {{ background:#0f172a; color:#f8fafc; padding:18px 0; }}
    .nav {{ display:flex; justify-content:space-between; align-items:center; }}
    .hero {{ padding:68px 0 42px; display:grid; grid-template-columns:1.2fr 1fr; gap:28px; align-items:center; }}
    .box {{ background:#fff; border:1px solid #e2e8f0; border-radius:14px; padding:22px; }}
    .stats {{ display:grid; grid-template-columns:repeat(3,1fr); gap:14px; margin:24px 0 56px; }}
    .kpi {{ background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:18px; }}
    .kpi strong {{ display:block; font-size:26px; color:#0284c7; }}
    input {{ width:100%; padding:10px 12px; border:1px solid #cbd5e1; border-radius:8px; font-size:14px; box-sizing:border-box; }}
    button {{ margin-top:10px; width:100%; padding:10px; border:0; border-radius:8px; background:#0284c7; color:#fff; font-weight:600; cursor:pointer; }}
    footer {{ border-top:1px solid #e2e8f0; padding:24px 0 40px; font-size:13px; color:#64748b; display:flex; justify-content:space-between; flex-wrap:wrap; gap:12px; }}
    @media (max-width:820px) {{ .hero, .stats {{ grid-template-columns:1fr; }} }}
  </style>
</head>
<body>
  <header><div class="wrap nav"><strong>{b} Logistics</strong><span style="font-size:13px;color:#94a3b8;">{d} · {e}</span></div></header>
  <main class="wrap">
    <section class="hero">
      <div>
        <span style="font-size:12px;font-weight:700;color:#0284c7;text-transform:uppercase;">B2B Цепочки поставок</span>
        <h1 style="margin:10px 0 14px;font-size:clamp(30px,4vw,44px);line-height:1.12;">Контроль сборных грузов и температурных перевозок</h1>
        <p style="margin:0;color:#475569;font-size:15px;">{b} Logistics объединяет распределительные терминалы, автопарк с телеметрией и электронный документооборот.</p>
      </div>
      <div class="box">
        <div style="font-weight:600;margin-bottom:10px;">Проверка статуса накладной</div>
        <form id="track-form">
          <input type="text" required placeholder="Например: GL-2026-48102">
          <button type="submit">Проверить статус</button>
          <div id="track-res" style="margin-top:10px;font-size:13px;color:#475569;"></div>
        </form>
      </div>
    </section>
    <section class="stats">
      <div class="kpi"><strong>99.4%</strong><span style="font-size:13px;color:#64748b;">Доставка точно в окно</span></div>
      <div class="kpi"><strong>14 хабов</strong><span style="font-size:13px;color:#64748b;">Кросс-докинг и хранение</span></div>
      <div class="kpi"><strong>24/7</strong><span style="font-size:13px;color:#64748b;">Диспетчерский контроль</span></div>
    </section>
    <footer><span>© 2026 {b} Logistics</span><span>Диспетчерская: {e}</span></footer>
  </main>
  <script>
    document.getElementById("track-form").addEventListener("submit", function (ev) {{
      ev.preventDefault();
      document.getElementById("track-res").textContent = "Накладная не найдена в открытом реестре. Обратитесь к менеджеру: {e}";
    }});
  </script>
</body>
</html>
"""


def _render_dev_journal_html(brand: str, email: str, domain: str) -> str:
    b = html.escape(brand)
    e = html.escape(email)
    d = html.escape(domain or "notes.local")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{b} — Engineering Journal</title>
  <link rel="icon" type="image/svg+xml" href="/favicon.svg">
  <style>
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Inter",sans-serif; background:#0b0f19; color:#e2e8f0; line-height:1.65; }}
    .wrap {{ max-width:780px; margin:0 auto; padding:48px 22px; }}
    .meta {{ font-size:12px; color:#94a3b8; font-family:ui-monospace,monospace; }}
    article {{ border:1px solid #1e293b; background:#111827; border-radius:14px; padding:22px; margin-top:18px; }}
    article h2 {{ margin:8px 0; font-size:19px; color:#f8fafc; }}
    article p {{ margin:0; font-size:14px; color:#94a3b8; }}
    footer {{ margin-top:42px; padding-top:20px; border-top:1px solid #1e293b; font-size:12px; color:#64748b; display:flex; justify-content:space-between; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="meta">{d} · ENGINEERING ARCHIVE</div>
    <h1 style="margin:8px 0 6px;font-size:32px;letter-spacing:-0.03em;">{b} Technical Notes</h1>
    <p style="margin:0 0 28px;color:#94a3b8;font-size:15px;">Benchmarks, SQLite tuning, Linux kernel parameters, and static web performance studies.</p>
    <article><div class="meta">2026-11-28 · LINUX</div><h2>Tuning TCP Congestion Control and Queue Disciplines</h2><p>Comparing cubic and BBR with fq qdisc under 1.5% synthetic packet loss across European transit links.</p></article>
    <article><div class="meta">2026-10-14 · STORAGE</div><h2>SQLite WAL Checkpointing Under Concurrent Read Workloads</h2><p>Practical notes on busy_timeout, synchronous=NORMAL, and avoiding write amplification on small NVMe volumes.</p></article>
    <article><div class="meta">2026-09-03 · HTTP/2</div><h2>Zero-Dependency Static Frontends for Instant First Paint</h2><p>Why inlining critical styles and vector favicons eliminates render-blocking waterfalls on high-latency links.</p></article>
    <footer><span>© 2026 {b}</span><span>Contact: {e}</span></footer>
  </div>
</body>
</html>
"""


def resolve_decoy_template(template_name: str, domain: str = "") -> str:
    if template_name in _REAL_PRESETS:
        return template_name
    if template_name == "minimal-blog":
        return "cloud-platform"
    if template_name == "docs-landing":
        return "dev-journal"
    # Deterministic per-domain pseudo-random selection for "random"
    seed = (domain or "default").strip().lower().encode("utf-8")
    idx = int(hashlib.sha256(seed).hexdigest()[:8], 16) % len(_REAL_PRESETS)
    return _REAL_PRESETS[idx]


def render_decoy_site(
    template_name: str,
    domain: str = "",
    custom_html: str = "",
) -> dict[str, str]:
    """Return static decoy site files (index.html, robots.txt, favicon.svg) with zero external dependencies."""
    brand, email = _brand_from_domain(domain)
    if template_name == "custom" and custom_html.strip():
        index_html = custom_html.strip() + "\n"
    else:
        resolved = resolve_decoy_template(template_name, domain=domain)
        if resolved == "status-page":
            index_html = _render_status_page_html(brand, email, domain)
        elif resolved == "design-studio":
            index_html = _render_design_studio_html(brand, email, domain)
        elif resolved == "logistics-hub":
            index_html = _render_logistics_hub_html(brand, email, domain)
        elif resolved == "dev-journal":
            index_html = _render_dev_journal_html(brand, email, domain)
        else:
            index_html = _render_cloud_platform_html(brand, email, domain)

    return {
        "index.html": index_html,
        "robots.txt": _render_robots_txt(),
        "favicon.svg": _render_favicon_svg(brand),
    }
