from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.texts import status_dot


def main_menu_kb(*, has_access: bool, is_admin: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if has_access:
        rows.append(
            [
                InlineKeyboardButton(text="🔑 Моя подписка / QR", callback_data="menu:sub"),
                InlineKeyboardButton(text="🌐 Статус серверов", callback_data="menu:servers"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(text="🔄 Продлить доступ", callback_data="menu:renew"),
                InlineKeyboardButton(text="📖 Инструкция", callback_data="menu:guides"),
            ]
        )
    else:
        rows.append(
            [InlineKeyboardButton(text="📩 Запросить доступ", callback_data="menu:request")]
        )
        rows.append(
            [InlineKeyboardButton(text="📖 Инструкция", callback_data="menu:guides")]
        )

    if is_admin:
        rows.append(
            [InlineKeyboardButton(text="🛠 Админ-панель", callback_data="adm:menu")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscription_kb(*, has_sub_url: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if has_sub_url:
        rows.append([InlineKeyboardButton(text="📱 Отправить QR-код", callback_data="menu:qr")])
    rows.append([InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_home_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu:home")]
        ]
    )


def servers_status_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Обновить", callback_data="menu:servers"),
                InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu:home"),
            ]
        ]
    )


def admin_renew_request_kb(client_id: str, user_tg_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ +30 дней",
                    callback_data=f"adm:renew:{client_id}:30:{user_tg_id}",
                ),
                InlineKeyboardButton(
                    text="✅ +90 дней",
                    callback_data=f"adm:renew:{client_id}:90:{user_tg_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"adm:reject:{user_tg_id}",
                )
            ],
        ]
    )


GRANT_PROTOCOLS: tuple[tuple[int, str, str], ...] = (
    (1, "vless_xhttp", "VLESS XHTTP"),
    (2, "vless_vision", "VLESS Vision"),
    (4, "hysteria2", "Hysteria2"),
    (8, "amneziawg", "AmneziaWG"),
)
DEFAULT_GRANT_MASK = 7  # VLESS XHTTP + VLESS Vision + Hysteria2


def mask_to_protocols(mask: int) -> list[str]:
    return [key for bit, key, _ in GRANT_PROTOCOLS if mask & bit]


def admin_access_request_kb(user_tg_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Выдать на 30 дней",
                    callback_data=f"adm:gp:{user_tg_id}:30:{DEFAULT_GRANT_MASK}",
                ),
                InlineKeyboardButton(
                    text="✅ Выдать на 90 дней",
                    callback_data=f"adm:gp:{user_tg_id}:90:{DEFAULT_GRANT_MASK}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"adm:reject:{user_tg_id}",
                )
            ],
        ]
    )


def admin_grant_protocols_kb(
    user_tg_id: int,
    days: int,
    mask: int,
) -> InlineKeyboardMarkup:
    proto_buttons = [
        InlineKeyboardButton(
            text=f"{'☑️' if (mask & bit) else '⬜️'} {label}",
            callback_data=f"adm:gp:{user_tg_id}:{days}:{mask ^ bit}",
        )
        for bit, _, label in GRANT_PROTOCOLS
    ]
    rows: list[list[InlineKeyboardButton]] = [
        proto_buttons[:2],
        proto_buttons[2:],
        [
            InlineKeyboardButton(
                text=f"🚀 Подтвердить и выдать ({days} дн.)",
                callback_data=f"adm:gc:{user_tg_id}:{days}:{mask}",
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=f"adm:gb:{user_tg_id}",
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"adm:reject:{user_tg_id}",
            ),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="👥 Клиенты", callback_data="adm:u:0"),
                InlineKeyboardButton(text="⏳ Истекают (3д)", callback_data="adm:expiring"),
            ],
            [InlineKeyboardButton(text="🔄 Обновить сводку", callback_data="adm:menu")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu:home")],
        ]
    )


def admin_clients_list_kb(
    items: list[dict[str, Any]],
    *,
    page: int,
    per_page: int = 6,
) -> InlineKeyboardMarkup:
    total = len(items)
    total_pages = max(1, (total + per_page - 1) // per_page)
    safe_page = max(0, min(page, total_pages - 1))
    chunk = items[safe_page * per_page : (safe_page + 1) * per_page]

    rows: list[list[InlineKeyboardButton]] = []
    for row in chunk:
        c = row["client"]
        dot = status_dot(c)
        days = "∞" if c.get("expires_at") is None else f"{c.get('days_left', 0)}д"
        label = f"{dot} {c['name']} · {days}"
        rows.append(
            [InlineKeyboardButton(text=label, callback_data=f"ac:{c['id']}:{safe_page}")]
        )

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav.append(
                InlineKeyboardButton(text="◀️", callback_data=f"adm:u:{safe_page - 1}")
            )
        nav.append(
            InlineKeyboardButton(
                text=f"{safe_page + 1} / {total_pages}",
                callback_data="adm:noop",
            )
        )
        if safe_page < total_pages - 1:
            nav.append(
                InlineKeyboardButton(text="▶️", callback_data=f"adm:u:{safe_page + 1}")
            )
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="⬅️ Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_expiring_list_kb(items: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for row in items[:10]:
        c = row["client"]
        days = f"{c.get('days_left', 0)}д"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"⏳ {c['name']} · осталось {days}",
                    callback_data=f"ac:{c['id']}:0",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="⬅️ Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_client_card_kb(
    bundle: dict[str, Any],
    *,
    back_page: int = 0,
) -> InlineKeyboardMarkup:
    c = bundle["client"]
    cid = str(c["id"])
    enabled = bool(c.get("enabled", True))
    use_warp = bool(c.get("use_warp", False))
    max_dev = int(c.get("max_devices") or 0)
    limit_bytes = int(c.get("traffic_limit_bytes") or 0)
    limit_gb = round(limit_bytes / (1024**3)) if limit_bytes > 0 else 0
    has_sub = bool(bundle.get("sub_url"))

    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="+30 дн.", callback_data=f"ar:{cid}:30:{back_page}"),
            InlineKeyboardButton(text="+90 дн.", callback_data=f"ar:{cid}:90:{back_page}"),
            InlineKeyboardButton(text="+365 дн.", callback_data=f"ar:{cid}:365:{back_page}"),
            InlineKeyboardButton(text="∞", callback_data=f"ar:{cid}:0:{back_page}"),
        ],
        [
            InlineKeyboardButton(
                text="🔄 Сбросить трафик",
                callback_data=f"ar_rst:{cid}:{back_page}",
            ),
            InlineKeyboardButton(
                text=f"📊 Лимит: {f'{limit_gb} ГБ' if limit_gb > 0 else '∞'}",
                callback_data=f"ar_lim:{cid}:{back_page}",
            ),
        ],
        [
            InlineKeyboardButton(
                text="⏸ Отключить" if enabled else "▶️ Включить",
                callback_data=f"at:{cid}:{back_page}",
            ),
            InlineKeyboardButton(
                text=f"🛡 WARP: {'Вкл' if use_warp else 'Выкл'}",
                callback_data=f"aw:{cid}:{back_page}",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"📲 Устр.: {'≤' + str(max_dev) if max_dev > 0 else '∞'}",
                callback_data=f"ad:{cid}:{back_page}",
            ),
            *(
                [InlineKeyboardButton(text="📱 QR-код", callback_data=f"aq:{cid}")]
                if has_sub
                else []
            ),
        ],
        [
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"ax:{cid}:{back_page}"),
            InlineKeyboardButton(text="⬅️ К списку", callback_data=f"adm:u:{back_page}"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_delete_confirm_kb(client_id: str, *, back_page: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 Да, удалить",
                    callback_data=f"axc:{client_id}:{back_page}",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data=f"ac:{client_id}:{back_page}",
                ),
            ]
        ]
    )
