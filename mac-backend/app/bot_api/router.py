from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import Settings
from app.db.models import ClientCreate, ClientRead, ClientRenewRequest, ClientUpdate
from app.db.repository import (
    ClientAlreadyExistsError,
    ClientRepository,
    ServerRepository,
    SettingsRepository,
)


class BotClientPublic(BaseModel):
    """Public client view for Bot API (excludes raw VPN secrets like vless_uuid / hy2 password / sub_token)."""

    id: str
    name: str
    tg_id: str | None = None
    use_warp: bool = False
    enabled_protocols: list[str] = Field(default_factory=list)
    max_devices: int = 0
    enabled: bool
    status: str
    expires_at: str | None = None
    days_left: int | None = None
    traffic_limit_bytes: int = 0
    traffic_up_bytes: int = 0
    traffic_down_bytes: int = 0
    traffic_total_bytes: int = 0
    traffic_percent: float | None = None
    last_seen_at: str | None = None
    online: bool = False
    payment_note: str = ""
    notes: str = ""
    created_at: str
    updated_at: str


class BotUserResponse(BaseModel):
    client: BotClientPublic
    sub_url: str | None = None
    sync_confirmed: bool = True
    synced_servers: int = 0
    sync_errors: list[str] = Field(default_factory=list)
    skipped_offline: list[str] = Field(default_factory=list)


def _extract_sync_meta(sync_res: object) -> dict[str, object]:
    if not isinstance(sync_res, dict):
        return {
            "sync_confirmed": True,
            "synced_servers": 0,
            "sync_errors": [],
            "skipped_offline": [],
        }
    synced_count = int(sync_res.get("synced_count") or 0)
    raw_errors = list(sync_res.get("errors") or [])
    skipped_offline = [str(x) for x in (sync_res.get("skipped_offline") or [])]
    sync_errors: list[str] = []
    for item in raw_errors:
        if isinstance(item, dict):
            sync_errors.append(f"{item.get('server_name', 'VPS')}: {item.get('error', 'ошибка синхронизации')}")
        else:
            sync_errors.append(str(item))
    if synced_count == 0 and not sync_errors:
        if skipped_offline:
            sync_errors.append(
                f"Нет подключённых VPS для применения (офлайн: {', '.join(skipped_offline)})"
            )
        else:
            sync_errors.append("В панели нет подключённых VPS для применения доступа")
    sync_confirmed = synced_count > 0 and len(raw_errors) == 0
    return {
        "sync_confirmed": sync_confirmed,
        "synced_servers": synced_count,
        "sync_errors": sync_errors,
        "skipped_offline": skipped_offline,
    }


def _to_bot_client(client: ClientRead) -> BotClientPublic:
    return BotClientPublic.model_validate(client.model_dump())


def create_bot_router(
    settings: Settings,
    clients: ClientRepository,
    servers: ServerRepository,
    app_settings: SettingsRepository | None = None,
    on_clients_changed: Callable[[bool], Awaitable[object]] | None = None,
    get_server_state: Callable[[str], Awaitable[str]] | None = None,
) -> APIRouter:
    def _effective_token() -> str:
        if settings.bot_api_token:
            return settings.bot_api_token
        if app_settings is not None:
            saved = app_settings.get_json("bot_api") or {}
            return str(saved.get("token") or "")
        return ""

    def verify_token(authorization: str | None = Header(default=None)) -> None:
        token = _effective_token().strip()
        if not token:
            raise HTTPException(
                status_code=503,
                detail="Bot API отключён: сначала сгенерируйте токен в настройках панели или задайте VPSPANEL_BOT_API_TOKEN",
            )
        expected = f"Bearer {token}"
        if not authorization or not hmac.compare_digest(
            authorization.encode("utf-8"), expected.encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="Неверный токен Bot API")

    router = APIRouter(
        prefix="/api/bot/v1",
        tags=["bot"],
        dependencies=[Depends(verify_token)],
    )

    @router.get("/health")
    async def bot_health() -> dict[str, object]:
        all_clients = clients.list_clients()
        return {
            "status": "ok",
            "clients_total": len(all_clients),
            "clients_with_tg": sum(1 for c in all_clients if c.tg_id),
            "servers_total": len(servers.list_servers()),
        }

    def _compute_sub_url(client: ClientRead) -> str | None:
        if app_settings is not None:
            sub_cfg = app_settings.get_json("subscription") or {}
            unified = str(sub_cfg.get("unified_domain") or "").strip().lower().rstrip(".")
            if unified:
                return f"https://{unified}/sub/{client.sub_token}"
        for srv in servers.list_servers():
            if srv.domain:
                return f"https://{srv.domain}/sub/{client.sub_token}"
        return None

    @router.get("/users", response_model=list[BotUserResponse])
    async def list_bot_users(q: str = Query(default="")) -> list[BotUserResponse]:
        items = clients.list_clients()
        needle = q.strip().lower()
        if needle:
            items = [
                c
                for c in items
                if needle in c.name.lower()
                or needle in (c.tg_id or "").lower()
                or needle in (c.payment_note or "").lower()
            ]
        return [BotUserResponse(client=_to_bot_client(c), sub_url=_compute_sub_url(c)) for c in items]

    @router.get("/users/by-tg/{tg_id}", response_model=BotUserResponse)
    async def get_user_by_tg(tg_id: str) -> BotUserResponse:
        client = clients.get_client_by_tg_id(tg_id)
        if not client:
            raise HTTPException(status_code=404, detail="Пользователь с таким tg_id не найден")
        return BotUserResponse(client=_to_bot_client(client), sub_url=_compute_sub_url(client))

    @router.get("/users/by-tg/{tg_id}/servers")
    async def get_user_servers_by_tg(tg_id: str) -> list[dict[str, object]]:
        client = clients.get_client_by_tg_id(tg_id)
        if not client:
            raise HTTPException(status_code=404, detail="Пользователь с таким tg_id не найден")
        all_servers = servers.list_servers()
        matrix = client.server_protocols or {}
        base_protos = list(client.enabled_protocols or [])

        result: list[dict[str, object]] = []
        for idx, srv in enumerate(all_servers):
            if client.multi_server_enabled:
                protos = list(matrix[srv.id]) if matrix else base_protos
                if matrix and not protos:
                    continue
            else:
                if idx > 0:
                    continue
                protos = base_protos

            state = await get_server_state(srv.id) if get_server_state else "unknown"
            result.append(
                {
                    "id": srv.id,
                    "name": srv.name,
                    "domain": srv.domain,
                    "state": state,
                    "online": state == "connected",
                    "protocols": protos,
                }
            )
        return result

    @router.post("/users", response_model=BotUserResponse, status_code=201)
    async def create_bot_user(payload: ClientCreate) -> BotUserResponse:
        before_sig = clients.compute_runtime_config_signature()
        try:
            client = clients.create_client(payload)
        except ClientAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        sync_meta: dict[str, object] = {}
        if on_clients_changed is not None:
            after_sig = clients.compute_runtime_config_signature()
            sync_res = await on_clients_changed(before_sig != after_sig)
            sync_meta = _extract_sync_meta(sync_res)
        return BotUserResponse(
            client=_to_bot_client(client),
            sub_url=_compute_sub_url(client),
            **sync_meta,  # type: ignore[arg-type]
        )

    @router.post("/users/{client_id}/renew", response_model=BotUserResponse)
    async def renew_bot_user(client_id: str, payload: ClientRenewRequest) -> BotUserResponse:
        before_sig = clients.compute_runtime_config_signature()
        updated = clients.renew_client(client_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        if on_clients_changed is not None:
            after_sig = clients.compute_runtime_config_signature()
            await on_clients_changed(before_sig != after_sig)
        return BotUserResponse(client=_to_bot_client(updated), sub_url=_compute_sub_url(updated))

    @router.get("/users/expiring", response_model=list[BotUserResponse])
    async def list_expiring_users(within_days: int = Query(default=3, ge=1, le=90)) -> list[BotUserResponse]:
        items = clients.list_expiring(within_days=within_days)
        return [BotUserResponse(client=_to_bot_client(c), sub_url=_compute_sub_url(c)) for c in items]

    @router.get("/users/{client_id}", response_model=BotUserResponse)
    async def get_bot_user(client_id: str) -> BotUserResponse:
        client = clients.get_client(client_id)
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        return BotUserResponse(client=_to_bot_client(client), sub_url=_compute_sub_url(client))

    @router.patch("/users/{client_id}", response_model=BotUserResponse)
    async def patch_bot_user(client_id: str, payload: ClientUpdate) -> BotUserResponse:
        before_sig = clients.compute_runtime_config_signature()
        try:
            updated = clients.update_client(client_id, payload)
        except ClientAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        if on_clients_changed is not None:
            after_sig = clients.compute_runtime_config_signature()
            await on_clients_changed(before_sig != after_sig)
        return BotUserResponse(client=_to_bot_client(updated), sub_url=_compute_sub_url(updated))

    @router.delete("/users/{client_id}")
    async def delete_bot_user(client_id: str) -> dict[str, object]:
        before_sig = clients.compute_runtime_config_signature()
        deleted = clients.delete_client(client_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        if on_clients_changed is not None:
            after_sig = clients.compute_runtime_config_signature()
            await on_clients_changed(before_sig != after_sig)
        return {"ok": True, "id": client_id}

    return router
