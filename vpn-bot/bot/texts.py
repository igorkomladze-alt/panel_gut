from __future__ import annotations

import html
import io
import re
from typing import Any

import segno

_CYR_TO_LAT: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "є": "ye", "і": "i", "ї": "yi", "ґ": "g",
}


def transliterate_slug(raw: str, *, max_len: int = 48) -> str:
    out: list[str] = []
    for ch in raw.strip().lower():
        if ch in _CYR_TO_LAT:
            out.append(_CYR_TO_LAT[ch])
        elif ch.isascii() and (ch.isalnum() or ch in "._-"):
            out.append(ch)
        elif ch.isspace():
            out.append("-")
    slug = re.sub(r"-{2,}", "-", "".join(out)).strip("._-")
    return slug[:max_len].strip("._-")


def build_tg_client_name(
    user_tg_id: int,
    *,
    username: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> str:
    """Build a panel-safe client name from Telegram @username or transliterated full name."""
    if username and username.strip():
        cleaned = transliterate_slug(username.strip().lstrip("@"))
        if cleaned:
            return cleaned
    full_parts = [p.strip() for p in (first_name or "", last_name or "") if p and p.strip()]
    if full_parts:
        cleaned = transliterate_slug(" ".join(full_parts))
        if cleaned:
            return cleaned
    return f"tg-{user_tg_id}"


def format_bytes(num: int) -> str:
    if num <= 0:
        return "0 Б"
    units = ["Б", "КБ", "МБ", "ГБ", "ТБ"]
    val = float(num)
    idx = 0
    while val >= 1024 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{val:.1f} {units[idx]}" if val < 10 and idx > 0 else f"{val:.0f} {units[idx]}"


def status_dot(client: dict[str, Any]) -> str:
    st = str(client.get("status") or "")
    if st == "active":
        return "🟢"
    if st == "expired":
        return "🟡"
    if st == "quota_exceeded":
        return "🔴"
    return "⚪"


def status_label(client: dict[str, Any]) -> str:
    st = str(client.get("status") or "")
    if st == "active":
        return "🟢 Активен · онлайн" if client.get("online") else "🟢 Активен"
    if st == "expired":
        return "🟡 Истёк срок"
    if st == "quota_exceeded":
        return "🔴 Лимит трафика"
    return "⚪ Отключён"


def render_admin_client_card(bundle: dict[str, Any]) -> str:
    client = bundle["client"]
    name = html.escape(str(client.get("name", "—")))
    expires = (
        "Бессрочно"
        if client.get("expires_at") is None
        else f"{client.get('days_left', 0)} дн."
    )
    total = format_bytes(int(client.get("traffic_total_bytes") or 0))
    up = format_bytes(int(client.get("traffic_up_bytes") or 0))
    down = format_bytes(int(client.get("traffic_down_bytes") or 0))
    limit_bytes = int(client.get("traffic_limit_bytes") or 0)
    limit = format_bytes(limit_bytes) if limit_bytes > 0 else "∞"
    max_dev = int(client.get("max_devices") or 0)
    devices = f"≤{max_dev} устр." if max_dev > 0 else "∞ (без лимита)"
    warp = "Вкл" if client.get("use_warp") else "Выкл"
    tg_id = client.get("tg_id")
    tg_line = f"<code>{html.escape(str(tg_id))}</code>" if tg_id else "не привязан"
    note = str(client.get("payment_note") or "").strip()
    sub_url = bundle.get("sub_url")

    lines = [
        f"👤 <b>{name}</b>",
        f"{status_label(client)}",
        "",
        "<blockquote>"
        f"⏳ <b>Срок:</b> {expires}\n"
        f"📊 <b>Трафик:</b> <code>{total}</code> / <code>{limit}</code> (↑ {up} · ↓ {down})\n"
        f"📲 <b>Устройства:</b> {devices}\n"
        f"🛡 <b>WARP:</b> {warp}\n"
        f"🆔 <b>Telegram:</b> {tg_line}"
        + (f"\n📝 <b>Заметка:</b> {html.escape(note)}" if note else "")
        + "</blockquote>",
    ]
    if sub_url:
        lines.append(f"\n🔗 <code>{html.escape(str(sub_url))}</code>")
    return "\n".join(lines)


def render_profile_text(brand: str, bundle: dict[str, Any]) -> str:
    client = bundle["client"]
    name = html.escape(str(client.get("name", "—")))
    expires = (
        "Бессрочно"
        if client.get("expires_at") is None
        else f"осталось {client.get('days_left', 0)} дн."
    )
    used = format_bytes(int(client.get("traffic_total_bytes") or 0))
    limit_bytes = int(client.get("traffic_limit_bytes") or 0)
    limit = format_bytes(limit_bytes) if limit_bytes > 0 else "безлимит"
    max_dev = int(client.get("max_devices") or 0)
    devices = f"до {max_dev}" if max_dev > 0 else "без ограничений"

    return (
        f"<b>{html.escape(brand)} · Ваш доступ</b>\n\n"
        f"Профиль: <code>{name}</code>\n"
        f"Статус: {status_label(client)}\n"
        f"Срок: <b>{expires}</b>\n"
        f"Трафик: <code>{used}</code> / <code>{limit}</code>\n"
        f"Устройства: {devices}"
    )


def render_no_access_text(brand: str, tg_id: int, support: str) -> str:
    support_line = (
        f"\nПоддержка: {html.escape(support)}"
        if support.strip()
        else "\nОбратитесь к администратору для активации доступа."
    )
    return (
        f"<b>{html.escape(brand)}</b>\n\n"
        f"К вашему Telegram ID (<code>{tg_id}</code>) пока не привязана подписка.\n"
        f"Вы можете отправить заявку администратору кнопкой ниже.{support_line}"
    )


def render_guides_text(brand: str) -> str:
    return (
        f"<b>Инструкция подключения · {html.escape(brand)}</b>\n\n"
        "<b>1. iPhone / Android / macOS / Windows (Happ / Hiddify)</b>\n"
        "• Установите <b>Happ</b> или <b>Hiddify</b>.\n"
        "• Скопируйте ссылку подписки из раздела «Моя подписка» или отсканируйте QR-код.\n"
        "• В приложении нажмите «+» → «Добавить из буфера» или «Сканировать QR».\n\n"
        "<b>2. Роутер Keenetic (XKeen / AmneziaWG)</b>\n"
        "• Для AmneziaWG запросите <code>.conf</code> у администратора.\n"
        "• Все обновления серверов автоматически подтянутся по подписке."
    )


_PROTO_LABELS: dict[str, str] = {
    "vless_xhttp": "VLESS XHTTP",
    "vless_vision": "VLESS Vision",
    "hysteria2": "Hysteria2",
    "amneziawg": "AmneziaWG",
}

_SUBSCRIPTION_PROTOS = {"vless_xhttp", "vless_vision", "hysteria2"}


def format_protocols_list(protocols: list[str]) -> str:
    if not protocols:
        return "не выбраны"
    return ", ".join(_PROTO_LABELS.get(p, p) for p in protocols)


def render_grant_protocol_picker_text(
    user_tg_id: int,
    days: int,
    protocols: list[str],
) -> str:
    chosen = format_protocols_list(protocols)
    return (
        "<b>🛠 Настройка выдачи доступа</b>\n\n"
        f"Telegram ID: <code>{user_tg_id}</code>\n"
        f"Срок: <b>{days} дн.</b>\n"
        f"Выбранные протоколы: <code>{html.escape(chosen)}</code>\n\n"
        "Отметьте нужные протоколы и нажмите <b>«Подтвердить и выдать»</b>:"
    )


def render_access_granted_text(
    brand: str,
    *,
    days: int,
    protocols: list[str],
    sub_url: str | None,
) -> str:
    chosen = format_protocols_list(protocols)
    proto_set = set(protocols)
    has_sub_protos = bool(proto_set & _SUBSCRIPTION_PROTOS)

    lines = [
        f"🎉 <b>Доступ открыт · {html.escape(brand)}</b>",
        "",
        f"Срок: <b>{days} дн.</b>",
        f"Выданные протоколы: <code>{html.escape(chosen)}</code>",
    ]

    if has_sub_protos:
        if sub_url:
            lines.extend(
                [
                    "",
                    "<b>🔗 Ссылка на подписку:</b>",
                    f"<code>{html.escape(sub_url)}</code>",
                    "",
                    "<b>📲 Как подключиться (iPhone / Android / macOS / Windows):</b>",
                    "1. Установите <b>Happ</b> или <b>Hiddify</b>.",
                    "2. Нажмите «+» → <b>«Сканировать QR»</b> (QR-код отправлен ниже) или <b>«Добавить из буфера»</b> (скопируйте ссылку выше).",
                    "3. Выберите сервер и включите VPN.",
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    "⚠️ Ссылка подписки пока недоступна (не привязан домен с TLS). Обратитесь к администратору.",
                ]
            )
        if "hysteria2" in proto_set:
            lines.append(
                "ℹ️ <i>Hysteria2 работает по UDP/QUIC — обычный TCP-пинг в клиенте может не отвечать; проверяйте работу реальным подключением или URL-тестом.</i>"
            )

    if "amneziawg" in proto_set:
        lines.extend(
            [
                "",
                "<b>🛡 AmneziaWG (AmneziaVPN / Keenetic):</b>",
                "• Установите <b>AmneziaVPN</b> (или настройте интерфейс на Keenetic) и запросите у администратора файл <code>.conf</code>.",
            ]
        )

    return "\n".join(lines)


def render_user_servers_text(brand: str, servers: list[dict[str, Any]]) -> str:
    if not servers:
        return (
            f"🌐 <b>Статус серверов · {html.escape(brand)}</b>\n\n"
            "Для вашего профиля пока нет доступных серверов."
        )

    online_cnt = sum(1 for s in servers if s.get("online"))
    lines = [
        f"🌐 <b>Доступные серверы · {html.escape(brand)}</b>",
        f"Онлайн: <b>{online_cnt} из {len(servers)}</b>",
        "",
    ]
    rows: list[str] = []
    for srv in servers:
        name = html.escape(str(srv.get("name") or "VPS"))
        online = bool(srv.get("online"))
        state = str(srv.get("state") or "")
        dot = "🟢" if online else ("🔴" if state == "error" else "⚪")
        status_txt = "работает" if online else ("ошибка" if state == "error" else "отключён")
        protos = [
            _PROTO_LABELS.get(str(p), str(p))
            for p in (srv.get("protocols") or [])
        ]
        proto_part = f" · <code>{', '.join(protos)}</code>" if protos else ""
        rows.append(f"{dot} <b>{name}</b> — {status_txt}{proto_part}")

    lines.append("<blockquote>" + "\n".join(rows) + "</blockquote>")
    return "\n".join(lines)


def make_qr_png(content: str) -> bytes:
    buf = io.BytesIO()
    qr = segno.make(content, error="m")
    qr.save(buf, kind="png", scale=8, border=3)
    return buf.getvalue()
