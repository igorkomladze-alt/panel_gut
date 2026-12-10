from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any

import httpx


_GEOIP_CACHE: dict[str, dict[str, str]] = {}
_ISO2_RE = re.compile(r"^[A-Za-z]{2}\Z")


def country_code_to_flag(code: str) -> str:
    """Convert a 2-letter ISO-3166 country code (e.g. 'FI') into a Unicode emoji flag ('🇫🇮')."""
    clean = (code or "").strip().upper()
    if not _ISO2_RE.match(clean):
        return ""
    return chr(0x1F1E6 + ord(clean[0]) - ord("A")) + chr(0x1F1E6 + ord(clean[1]) - ord("A"))


def has_flag_emoji(text: str) -> bool:
    """Return True if text already contains a regional-indicator flag emoji."""
    return any(0x1F1E6 <= ord(ch) <= 0x1F1FF for ch in (text or ""))


def prepend_country_flag(name: str, flag: str) -> str:
    clean_name = (name or "").strip()
    clean_flag = (flag or "").strip()
    if not clean_flag or not clean_name or has_flag_emoji(clean_name):
        return clean_name
    return f"{clean_flag} {clean_name}"


def _resolve_public_ip(host: str) -> str:
    cleaned = (host or "").strip().lower().rstrip(".")
    if not cleaned:
        return ""
    try:
        addr = ipaddress.ip_address(cleaned)
        return "" if (addr.is_private or addr.is_loopback or addr.is_reserved or addr.is_multicast) else str(addr)
    except ValueError:
        pass
    try:
        resolved = socket.gethostbyname(cleaned)
        addr = ipaddress.ip_address(resolved)
        return "" if (addr.is_private or addr.is_loopback or addr.is_reserved or addr.is_multicast) else str(addr)
    except OSError:
        return ""


async def lookup_host_geoip(host: str, *, timeout: float = 3.0) -> dict[str, str]:
    """Best-effort GeoIP lookup for a public IP/domain. Never raises on network errors."""
    ip = _resolve_public_ip(host)
    if not ip:
        return {"ip": "", "country_code": "", "country_name": "", "flag": ""}
    if ip in _GEOIP_CACHE:
        return dict(_GEOIP_CACHE[ip])

    providers: list[tuple[str, Any]] = [
        (
            f"https://ipwho.is/{ip}",
            lambda d: (
                (str(d.get("country_code") or "").strip().upper(), str(d.get("country") or "").strip())
                if d.get("success") is True
                else ("", "")
            ),
        ),
        (
            f"https://ipinfo.io/{ip}/json",
            lambda d: (
                str(d.get("country") or "").strip().upper(),
                str(d.get("country") or "").strip().upper(),
            ),
        ),
    ]

    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        for url, parser in providers:
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    continue
                data: dict[str, Any] = resp.json()
                cc, cname = parser(data)
                flag = country_code_to_flag(cc)
                if cc and flag:
                    result = {
                        "ip": ip,
                        "country_code": cc,
                        "country_name": cname or cc,
                        "flag": flag,
                    }
                    _GEOIP_CACHE[ip] = result
                    return dict(result)
            except Exception:
                continue

    return {"ip": ip, "country_code": "", "country_name": "", "flag": ""}
