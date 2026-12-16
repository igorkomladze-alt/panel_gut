from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from app.drivers.base import ServiceDriver
from app.drivers.decoy_site import render_decoy_site, resolve_decoy_template
from app.drivers.subpage import render_subscription_page
from app.runtime import has_letsencrypt_cert
from app.state import AgentState


SUB_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}\Z")
USERINFO_RE = re.compile(r"^[A-Za-z0-9=; ]+\Z")
B64_RE = re.compile(r"^[A-Za-z0-9+/=]+\Z")
XHTTP_PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]{1,127}\Z")
EXTRA_BACKEND_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}\Z")
EXTRA_SNI_HOST_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\Z"
)
EXTRA_TARGET_RE = re.compile(r"^127\.0\.0\.1:(\d{2,5})\Z")


def _load_extra_sni_backends(gw_dir: Path) -> list[dict[str, Any]]:
    """Load optional host-local SNI routing overrides from /opt/vpspanel/data/gateway/extra_sni.json.

    Format:
      [{"name": "app_nginx", "sni": ["app.example.test"], "target": "127.0.0.1:8443"}]
    Only loopback targets (127.0.0.1:<port>) and valid hostnames are accepted.
    """
    extra_file = gw_dir / "extra_sni.json"
    if not extra_file.is_file():
        return []
    try:
        raw = json.loads(extra_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip().lower()
        target = str(item.get("target") or "").strip()
        sni_raw = item.get("sni")
        if not EXTRA_BACKEND_NAME_RE.match(name) or name in seen_names:
            continue
        m_target = EXTRA_TARGET_RE.match(target)
        if not m_target:
            continue
        port = int(m_target.group(1))
        if not (1 <= port <= 65535):
            continue
        if not isinstance(sni_raw, list):
            continue
        valid_snis: list[str] = []
        for h in sni_raw:
            host = str(h or "").strip().lower().rstrip(".")
            if EXTRA_SNI_HOST_RE.match(host) and host not in valid_snis:
                valid_snis.append(host)
        if not valid_snis:
            continue
        seen_names.add(name)
        result.append({"name": name, "sni": valid_snis, "target": target})
    return result


class GatewayDriver(ServiceDriver):
    name = "gateway"
    title = "Gateway (HAProxy + NGINX)"
    description = "SNI-маршрутизация на TCP 443 (Vision + XHTTP + NGINX заглушка) и публикация /sub/<token>."
    container_name = "vpspanel-gateway-haproxy"

    def is_enabled(self, state: AgentState) -> bool:
        return state.stack.gateway.enabled

    def primary_config_path(self) -> Path:
        return self.data_dir / "gateway" / "haproxy.cfg"

    def details(self, state: AgentState) -> dict[str, Any]:
        gw = state.stack.gateway
        domain = gw.domain.strip()
        self_steal_active = bool(gw.self_steal and domain and has_letsencrypt_cert(self.data_dir, domain))
        return {
            "domain": domain or "(без домена, self-signed fallback)",
            "self_steal_active": self_steal_active,
            "decoy_template": gw.decoy_template,
            "resolved_decoy_template": resolve_decoy_template(gw.decoy_template, domain=domain),
            "has_custom_decoy_html": bool(gw.custom_decoy_html.strip()),
            "reality_sni": domain if self_steal_active else gw.reality_sni,
            "xhttp_sni": domain if self_steal_active else gw.xhttp_sni,
            "xray_internal_port": gw.xray_internal_port,
            "xray_xhttp_internal_port": gw.xray_xhttp_internal_port,
        }

    def publish_subscription(
        self,
        sub_token: str,
        base64_payload: str,
        userinfo_header: str = "",
        profile_title: str = "GutPanel",
        routing_b64: str = "",
        max_devices: int = 0,
    ) -> Path:
        if not SUB_TOKEN_RE.match(sub_token):
            raise ValueError("Недопустимый формат sub_token")
        if userinfo_header and not USERINFO_RE.match(userinfo_header):
            raise ValueError("Недопустимый формат заголовка Subscription-Userinfo")
        if routing_b64 and not B64_RE.match(routing_b64):
            raise ValueError("Недопустимый формат заголовка routing")

        subs_dir = self.data_dir / "gateway" / "subs"
        sub_file = subs_dir / sub_token
        self._atomic_write(sub_file, base64_payload.strip() + "\n", mode=0o644)
        self._ensure_subpage_asset(subs_dir)

        clean_title = profile_title.strip() or "GutPanel"
        if all(ord(ch) < 128 for ch in clean_title):
            safe_title = re.sub(r"[^A-Za-z0-9._ -]", "", clean_title).strip() or "GutPanel"
        else:
            import base64 as _b64

            safe_title = "base64:" + _b64.b64encode(clean_title.encode("utf-8")).decode("ascii")
        loc_body = (
            f"    access_log off;\n"
            f"    if ($sub_serve_html = 1) {{\n"
            f"        rewrite ^ /_subpage/index.html last;\n"
            f"    }}\n"
            f"    default_type text/plain;\n"
            f"    add_header Cache-Control \"no-store\" always;\n"
            f"    add_header Profile-Update-Interval \"6\" always;\n"
            f"    add_header Profile-Title \"{safe_title}\" always;\n"
        )
        if userinfo_header:
            loc_body += f"    add_header Subscription-Userinfo \"{userinfo_header}\" always;\n"
        if routing_b64:
            loc_body += f'    add_header routing "happ://routing/onadd/{routing_b64}" always;\n'
        if max_devices > 0:
            loc_body += f"    add_header hwid-limit \"{int(max_devices)}\" always;\n"
        loc_body += f"    alias /var/www/vpspanel-subs/{sub_token};\n"

        loc_block = (
            f"location = /sub/{sub_token} {{\n{loc_body}}}\n"
            f"location = /{sub_token} {{\n{loc_body}}}\n"
        )

        snippet_file = subs_dir / "nginx_snippets" / f"{sub_token}.conf"
        self._atomic_write(snippet_file, loc_block, mode=0o644)
        return sub_file

    def _ensure_subpage_asset(self, subs_dir: Path) -> Path:
        subpage_file = subs_dir / "_subpage" / "index.html"
        html = render_subscription_page()
        if not subpage_file.is_file() or subpage_file.read_text(encoding="utf-8") != html:
            self._atomic_write(subpage_file, html, mode=0o644)
        return subpage_file

    def revoke_subscription(self, sub_token: str) -> bool:
        if not SUB_TOKEN_RE.match(sub_token):
            return False
        subs_dir = self.data_dir / "gateway" / "subs"
        removed = False
        sub_file = subs_dir / sub_token
        if sub_file.is_file():
            sub_file.unlink(missing_ok=True)
            removed = True
        snippet_file = subs_dir / "nginx_snippets" / f"{sub_token}.conf"
        if snippet_file.is_file():
            snippet_file.unlink(missing_ok=True)
            removed = True
        return removed

    def prune_subscriptions(self, allowed_tokens: set[str]) -> list[str]:
        subs_dir = self.data_dir / "gateway" / "subs"
        snippets_dir = subs_dir / "nginx_snippets"
        removed: set[str] = set()

        if subs_dir.is_dir():
            for entry in subs_dir.iterdir():
                if not entry.is_file():
                    continue
                token = entry.name
                if not SUB_TOKEN_RE.match(token):
                    continue
                if token not in allowed_tokens:
                    entry.unlink(missing_ok=True)
                    removed.add(token)

        if snippets_dir.is_dir():
            for entry in snippets_dir.iterdir():
                if not entry.is_file() or not entry.name.endswith(".conf"):
                    continue
                token = entry.name[: -len(".conf")]
                if not SUB_TOKEN_RE.match(token):
                    continue
                if token not in allowed_tokens:
                    entry.unlink(missing_ok=True)
                    removed.add(token)

        return sorted(removed)

    def render_configs(self, state: AgentState) -> dict[str, str]:
        gw = state.stack.gateway
        gw_dir = self.data_dir / "gateway"
        domain = gw.domain.strip()
        has_le = bool(domain and has_letsencrypt_cert(self.data_dir, domain))
        self_steal_active = bool(gw.self_steal and has_le)

        extra_backends = _load_extra_sni_backends(gw_dir)
        extra_use_lines: list[str] = []
        extra_backend_blocks: list[str] = []
        for eb in extra_backends:
            b_name = f"extra_{eb['name']}_back"
            cond = " || ".join(f"{{ req_ssl_sni -i {h} }}" for h in eb["sni"])
            extra_use_lines.append(f"    use_backend {b_name} if {cond}")
            extra_backend_blocks.append(
                f"backend {b_name}\n    server {eb['name']} {eb['target']}"
            )
        extra_backend_tail = ("\n" + "\n\n".join(extra_backend_blocks) + "\n") if extra_backend_blocks else ""

        if self_steal_active:
            # Self-steal mode: ALL TCP 443 traffic goes to Xray REALITY (:10443),
            # which authenticates REALITY Vision clients for `domain` and transparently
            # falls back EVERY other TLS request (browser, /sub/, /xhttp, hoster probes)
            # to local NGINX (:18080) serving ONLY our own Let's Encrypt cert for `domain`.
            # When host-local extra_sni.json backends are configured, inspect TLS ClientHello
            # SNI first so those domains bypass Xray and go straight to their loopback backend.
            sni_block = ""
            if extra_use_lines:
                sni_block = (
                    "    tcp-request inspect-delay 5s\n"
                    "    tcp-request content accept if { req_ssl_hello_type 1 }\n"
                    + "\n".join(extra_use_lines)
                    + "\n"
                )
            haproxy_cfg = (
                "global\n"
                "    log stdout format raw local0\n"
                "    maxconn 4096\n\n"
                "defaults\n"
                "    mode tcp\n"
                "    log global\n"
                "    timeout connect 5s\n"
                "    timeout client 300s\n"
                "    timeout server 300s\n\n"
                "frontend https_sni_in\n"
                "    bind *:443\n"
                + sni_block
                + "    default_backend xray_vision_back\n\n"
                f"backend xray_vision_back\n    server xray_vision 127.0.0.1:{gw.xray_internal_port}\n\n"
                f"backend nginx_decoy_back\n    server nginx 127.0.0.1:{gw.nginx_internal_port}\n"
                + extra_backend_tail
            )
        else:
            acl_lines = [
                f"    acl is_reality_sni req_ssl_sni -i {gw.reality_sni}",
                f"    acl is_xhttp_sni req_ssl_sni -i {gw.xhttp_sni}",
            ]
            use_lines = list(extra_use_lines)
            if domain:
                acl_lines.insert(0, f"    acl is_decoy_domain req_ssl_sni -i {domain}")
                use_lines.append("    use_backend nginx_decoy_back if is_decoy_domain")
            use_lines.extend(
                [
                    "    use_backend xray_xhttp_back if is_xhttp_sni",
                    "    use_backend xray_vision_back if is_reality_sni",
                ]
            )
            # Default backend is ALWAYS nginx_decoy_back so bare IP scans never receive a foreign cert
            haproxy_cfg = (
                "global\n"
                "    log stdout format raw local0\n"
                "    maxconn 4096\n\n"
                "defaults\n"
                "    mode tcp\n"
                "    log global\n"
                "    timeout connect 5s\n"
                "    timeout client 300s\n"
                "    timeout server 300s\n\n"
                "frontend https_sni_in\n"
                "    bind *:443\n"
                "    tcp-request inspect-delay 5s\n"
                "    tcp-request content accept if { req_ssl_hello_type 1 }\n\n"
                + "\n".join(acl_lines)
                + "\n\n"
                + "\n".join(use_lines)
                + "\n    default_backend nginx_decoy_back\n\n"
                f"backend xray_vision_back\n    server xray_vision 127.0.0.1:{gw.xray_internal_port}\n\n"
                f"backend xray_xhttp_back\n    server xray_xhttp 127.0.0.1:{gw.xray_xhttp_internal_port}\n\n"
                f"backend nginx_decoy_back\n    server nginx 127.0.0.1:{gw.nginx_internal_port}\n"
                + extra_backend_tail
            )

        server_name = domain or "_"
        if has_le:
            ssl_cert = f"/etc/letsencrypt/live/{domain}/fullchain.pem"
            ssl_key = f"/etc/letsencrypt/live/{domain}/privkey.pem"
        else:
            ssl_cert = "/etc/vpspanel-certs/selfsigned.crt"
            ssl_key = "/etc/vpspanel-certs/selfsigned.key"

        xhttp_path = (state.stack.xray.path or "/xhttp").strip()
        if not xhttp_path.startswith("/"):
            xhttp_path = "/" + xhttp_path
        if not XHTTP_PATH_RE.match(xhttp_path):
            raise ValueError("Недопустимый формат пути XHTTP для nginx")

        xhttp_location = ""
        if self_steal_active:
            # Xray XHTTP over HTTP/2 cleartext (h2c) behind NGINX:
            # grpc_pass speaks native HTTP/2 to Xray without HTTP/1.1 buffering/truncation.
            xhttp_blocks = [
                f"""
    location ^~ {xhttp_path} {{
        grpc_pass grpc://127.0.0.1:{gw.xray_xhttp_internal_port};
        grpc_set_header Host $host;
        grpc_set_header X-Real-IP $remote_addr;
        grpc_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        client_max_body_size 0;
        client_body_timeout 3600s;
        grpc_read_timeout 3600s;
        grpc_send_timeout 3600s;
    }}"""
            ]
            for c_item in state.stack.cascades:
                c_path = (c_item.inbound_path or "").strip()
                if not (c_item.enabled and c_path and c_item.inbound_port > 0):
                    continue
                if not c_path.startswith("/"):
                    c_path = "/" + c_path
                if not XHTTP_PATH_RE.match(c_path) or c_path == xhttp_path:
                    continue
                xhttp_blocks.append(
                    f"""
    location ^~ {c_path} {{
        grpc_pass grpc://127.0.0.1:{int(c_item.inbound_port)};
        grpc_set_header Host $host;
        grpc_set_header X-Real-IP $remote_addr;
        grpc_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        client_max_body_size 0;
        client_body_timeout 3600s;
        grpc_read_timeout 3600s;
        grpc_send_timeout 3600s;
    }}"""
                )
            xhttp_location = "".join(xhttp_blocks) + "\n"

        http80_location = (
            f"    location / {{\n        return 301 https://{domain}$request_uri;\n    }}\n"
            if has_le
            else "    root /usr/share/nginx/html;\n    index index.html;\n\n    location / {\n        try_files $uri $uri/ =404;\n    }\n"
        )
        hsts_header = (
            '    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;\n'
            if has_le
            else ""
        )
        hy2 = state.stack.hysteria2
        altsvc_header = (
            f'    add_header Alt-Svc \'h3=":{hy2.listen_port}"; ma=86400\' always;\n'
            if (has_le and hy2.enabled and hy2.mode == "http3_masquerade")
            else ""
        )

        extra_http80_servers = ""
        extra_sni_hosts = [h for eb in extra_backends for h in eb["sni"]]
        if extra_sni_hosts:
            extra_names = " ".join(extra_sni_hosts)
            extra_http80_servers = f"""
server {{
    listen 80;
    server_name {extra_names};

    location /.well-known/acme-challenge/ {{
        root /var/www/certbot;
    }}

    location / {{
        return 301 https://$host$request_uri;
    }}
}}
"""

        # Decoy site for the panel-wide unified subscription domain (separate SNI server block).
        # Files live under subs/_unified_html (mounted as /var/www/vpspanel-subs) so they are
        # never reachable through the main domain and no extra Docker mount is required.
        unified_domain = gw.unified_decoy_domain.strip()
        unified_active = bool(
            unified_domain and unified_domain != domain and unified_domain not in extra_sni_hosts
        )
        unified_servers = ""
        if unified_active:
            has_unified_le = has_letsencrypt_cert(self.data_dir, unified_domain)
            if has_unified_le:
                u_cert = f"/etc/letsencrypt/live/{unified_domain}/fullchain.pem"
                u_key = f"/etc/letsencrypt/live/{unified_domain}/privkey.pem"
            else:
                u_cert, u_key = ssl_cert, ssl_key
            u_hsts = hsts_header if has_unified_le else ""
            unified_servers = f"""
server {{
    listen 80;
    server_name {unified_domain};

    location /.well-known/acme-challenge/ {{
        root /var/www/certbot;
    }}

    location / {{
        return 301 https://$host$request_uri;
    }}
}}

server {{
    listen 127.0.0.1:{gw.nginx_internal_port} ssl;
    http2 on;
    server_name {unified_domain};

    ssl_certificate {u_cert};
    ssl_certificate_key {u_key};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
{u_hsts}    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-Content-Type-Options "nosniff" always;

    include /var/www/vpspanel-subs/nginx_snippets/*.conf;

    location = /_subpage/index.html {{
        internal;
        access_log off;
        default_type text/html;
        add_header Cache-Control "no-store" always;
        add_header X-Robots-Tag "noindex, nofollow" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header X-Content-Type-Options "nosniff" always;
        alias /var/www/vpspanel-subs/_subpage/index.html;
    }}

    root /var/www/vpspanel-subs/_unified_html;
    index index.html;

    location / {{
        try_files $uri $uri/ =404;
    }}
}}
"""

        subpage_maps = """map $http_accept $sub_wants_html {
    default 0;
    ~*text/html 1;
}

map $http_user_agent $sub_is_vpn_ua {
    default 0;
    ~*(Happ|Hiddify|Clash|Mihomo|FlClash|Koala|Shadowrocket|Streisand|v2ray|sing-box|Karing|Stash|Neko|Quantumult|Surge|Loon|FoXray|V2Box|curl|wget|python|Go-http-client|okhttp|Dart|Prizrak|vpn4tv) 1;
}

map "$arg_format:$sub_wants_html:$sub_is_vpn_ua:$http_user_agent" $sub_serve_html {
    default 0;
    ~^:1:0:Mozilla/ 1;
}
"""

        nginx_conf = f"""server_tokens off;

{subpage_maps}
server {{
    listen 80 default_server;
    server_name {server_name};

    location /.well-known/acme-challenge/ {{
        root /var/www/certbot;
    }}

{http80_location}}}
{extra_http80_servers}
server {{
    listen 127.0.0.1:{gw.nginx_internal_port} ssl;
    http2 on;
    server_name {server_name};

    ssl_certificate {ssl_cert};
    ssl_certificate_key {ssl_key};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    keepalive_requests 1000;
    http2_max_concurrent_streams 128;
{hsts_header}{altsvc_header}    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-Content-Type-Options "nosniff" always;

    include /var/www/vpspanel-subs/nginx_snippets/*.conf;

    location = /_subpage/index.html {{
        internal;
        access_log off;
        default_type text/html;
        add_header Cache-Control "no-store" always;
        add_header X-Robots-Tag "noindex, nofollow" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header X-Content-Type-Options "nosniff" always;
        alias /var/www/vpspanel-subs/_subpage/index.html;
    }}
{xhttp_location}
    root /usr/share/nginx/html;
    index index.html;

    location / {{
        try_files $uri $uri/ =404;
    }}
}}
{unified_servers}"""

        decoy_files = render_decoy_site(
            gw.decoy_template,
            domain=domain,
            custom_html=gw.custom_decoy_html,
        )

        (gw_dir / "subs" / "nginx_snippets").mkdir(parents=True, exist_ok=True)
        self._ensure_subpage_asset(gw_dir / "subs")
        # Legacy paths stay for readers. The containers mount the directories below,
        # so replacing a file inside them is visible without recreating the mount.
        self._atomic_write(gw_dir / "haproxy.cfg", haproxy_cfg, mode=0o644)
        self._atomic_write(gw_dir / "haproxy.d" / "haproxy.cfg", haproxy_cfg, mode=0o644)
        self._atomic_write(gw_dir / "nginx.conf", nginx_conf, mode=0o644)
        self._atomic_write(gw_dir / "nginx.d" / "default.conf", nginx_conf, mode=0o644)
        for fname, content in decoy_files.items():
            self._atomic_write(gw_dir / "html" / fname, content, mode=0o644)

        unified_html_dir = gw_dir / "subs" / "_unified_html"
        if unified_active:
            unified_files = render_decoy_site(
                gw.unified_decoy_template,
                domain=unified_domain,
                custom_html=gw.unified_decoy_custom_html,
            )
            for fname, content in unified_files.items():
                self._atomic_write(unified_html_dir / fname, content, mode=0o644)
        elif unified_html_dir.is_dir():
            shutil.rmtree(unified_html_dir, ignore_errors=True)

        return {
            "haproxy.cfg": haproxy_cfg,
            "nginx.conf": nginx_conf,
            "index.html": decoy_files["index.html"],
        }
