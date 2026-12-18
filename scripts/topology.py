"""Генерация обычного Compose V2. Здесь нет импортов Core/ERP/Web."""

import hashlib
import json
import secrets
from pathlib import Path
from urllib.parse import quote, urlsplit

from .settings import COORDINATION_SECRETS, ConfigurationError, check_secrets, private, write

POSTGRES = "postgres:18.6-alpine@sha256:10a5c69a83035ab5239f5620d708520e8b28f5aa1f2b20143e6024532edadfb5"
KEYCLOAK = (
    "quay.io/keycloak/keycloak:26.8.1@sha256:3f3c5f8e03c614774b4bd9173b88391fefa4153bfc010d8012d59ad825377332"
)
NGINX = "nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de"
REDIS = "redis:8.4.2-alpine@sha256:e1b6db24cb4fdd89f4bc9be09f671ea3bec92fbd7042554f76c34aa2be9b59ad"


def literal_env(value):
    # Double quotes encode control characters and quotes. Doubling a dollar
    # keeps Compose from applying host interpolation to a credential.
    return json.dumps(str(value), ensure_ascii=False).replace("$", "$$")


def bind(source, target):
    return {
        "type": "bind",
        "source": str(source),
        "target": target,
        "read_only": True,
        "bind": {"create_host_path": False},
    }


def health(command):
    return {
        "test": command,
        "interval": "5s",
        "timeout": "5s",
        "retries": 60,
        "start_period": "15s",
    }


def realm(c):
    def action(authenticator, priority, requirement="REQUIRED", **extra):
        return {
            "authenticator": authenticator,
            "priority": priority,
            "requirement": requirement,
            "authenticatorFlow": False,
            "userSetupAllowed": False,
            **extra,
        }

    audience = ["xarionix-core"] + (["xarionix-erp"] if c["ERP_ENABLED"] == "true" else [])
    return {
        "realm": "xarionix",
        "enabled": True,
        "sslRequired": "none" if c["MODE"] == "development" else "external",
        "registrationAllowed": False,
        "duplicateEmailsAllowed": False,
        "loginWithEmailAllowed": False,
        "bruteForceProtected": True,
        "accessTokenLifespan": 300,
        "rememberMe": False,
        "requiredActions": [
            {
                "alias": "CONFIGURE_TOTP",
                "name": "Configure OTP",
                "providerId": "CONFIGURE_TOTP",
                "enabled": True,
                "defaultAction": True,
                "priority": 10,
            }
        ],
        "browserFlow": "xarionix-browser",
        "authenticationFlows": [
            {
                "alias": "xarionix-browser",
                "providerId": "basic-flow",
                "topLevel": True,
                "builtIn": False,
                "authenticationExecutions": [
                    action("auth-cookie", 10, "ALTERNATIVE"),
                    {
                        "flowAlias": "xarionix-forms",
                        "priority": 20,
                        "requirement": "ALTERNATIVE",
                        "authenticatorFlow": True,
                    },
                ],
            },
            {
                "alias": "xarionix-forms",
                "providerId": "basic-flow",
                "topLevel": False,
                "builtIn": False,
                "authenticationExecutions": [
                    action("auth-username-password-form", 10),
                    {
                        "flowAlias": "xarionix-mfa",
                        "priority": 20,
                        "requirement": "CONDITIONAL",
                        "authenticatorFlow": True,
                    },
                ],
            },
            {
                "alias": "xarionix-mfa",
                "providerId": "basic-flow",
                "topLevel": False,
                "builtIn": False,
                "authenticationExecutions": [
                    action(
                        "conditional-level-of-authentication",
                        10,
                        authenticatorConfig="loa2",
                    ),
                    action("auth-otp-form", 20),
                ],
            },
        ],
        "authenticatorConfig": [
            {
                "alias": "loa2",
                "config": {"loa-condition-level": "2", "loa-max-age": "0"},
            }
        ],
        "clients": [
            {
                "clientId": "xarionix-core",
                "enabled": True,
                "protocol": "openid-connect",
                "bearerOnly": True,
            },
            {
                "clientId": c["CLIENT_ID"],
                "enabled": True,
                "protocol": "openid-connect",
                "publicClient": True,
                "standardFlowEnabled": True,
                "implicitFlowEnabled": False,
                "directAccessGrantsEnabled": False,
                "serviceAccountsEnabled": False,
                "redirectUris": [c["WEB_ORIGIN"] + "/auth/callback"],
                "webOrigins": [c["WEB_ORIGIN"]],
                "defaultClientScopes": ["basic", "profile", "email", "acr"],
                "attributes": {
                    "pkce.code.challenge.method": "S256",
                    "post.logout.redirect.uris": c["WEB_ORIGIN"] + "/auth/logged-out",
                    "acr.loa.map": '{"urn:xarionix:mfa":2}',
                    "default.acr.values": "urn:xarionix:mfa",
                },
                "protocolMappers": [
                    {
                        "name": a,
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-audience-mapper",
                        "config": {
                            "included.custom.audience": a,
                            "access.token.claim": "true",
                            "id.token.claim": "false",
                        },
                    }
                    for a in audience
                ],
            },
        ],
    }


def nginx(c):
    dev = c["MODE"] == "development"
    issuer = urlsplit(c["OIDC_ISSUER"])
    id_origin = f"{issuer.scheme}://{issuer.netloc}"
    tls = (
        ""
        if dev
        else "ssl_certificate /tls/web.crt; ssl_certificate_key /tls/web.key; ssl_protocols TLSv1.2 TLSv1.3;"
    )
    security = "" if dev else 'add_header Strict-Transport-Security "max-age=31536000" always;'

    def proxy(upstream, path="", *, bearer=True):
        parsed = urlsplit(upstream)
        verification = (
            "proxy_ssl_verify on; proxy_ssl_server_name on; proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;"
            if parsed.scheme == "https"
            else ""
        )
        return f"""set $service_upstream {upstream}; proxy_pass $service_upstream; {verification}
        proxy_set_header Host {parsed.netloc}; proxy_set_header Cookie ""; proxy_hide_header Set-Cookie;
        proxy_set_header X-Forwarded-Proto {"http" if dev else "https"}; proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Request-ID $request_id; proxy_connect_timeout 5s; proxy_read_timeout 180s;
        {"" if bearer else 'proxy_set_header Authorization "";'}"""

    core = c["CORE_URL"] or "http://core:8000"
    erp = c["ERP_URL"] or "http://erp:3000"
    erp_location = (
        f"""location ~ ^/api/v1/(?:auth/platform-context$|map(?:/|$)|address-objects(?:/|$)|address-types(?:/|$)|buildings(?:/|$)|entrances(?:/|$)|locations(?:/|$)|me/(?:permissions|profile)$) {{ {proxy(erp)} }}"""
        if c["ERP_ENABLED"] == "true"
        else ""
    )
    tiles = (
        f"location /map/tiles/ {{ {proxy('http://map-proxy:8080', bearer=False)} }}"
        if c["MAP_ENABLED"] == "true"
        else ""
    )
    asset = c["CUSTOM_ASSET_ORIGIN"]
    isolated = ""
    if asset:
        site = urlsplit(asset)
        isolated = f"""server {{
    listen {"8081" if dev else "8080 ssl"}; server_name {site.hostname}; {tls}
    access_log off; error_log /dev/null emerg; server_tokens off;
    resolver 127.0.0.11 ipv6=off valid=5s;
    {security}
    if ($http_host != "{site.netloc}") {{ return 404; }}
    location /assets/ {{
        if ($request_uri != $uri) {{ return 404; }}
        limit_except GET {{ deny all; }}
        set $asset_service http://core:8000;
        proxy_pass $asset_service;
        proxy_pass_request_headers off; proxy_pass_request_body off;
        proxy_set_header Content-Length ""; proxy_set_header Host {site.netloc};
        proxy_set_header Origin $http_origin; proxy_hide_header Set-Cookie;
        proxy_redirect off; proxy_buffering off;
    }}
    location / {{ return 404; }}
}}
"""
    return f"""server {{
    listen 8080{" ssl" if not dev else ""}; server_name {urlsplit(c["WEB_ORIGIN"]).hostname}; {tls}
    root /usr/share/nginx/html; index index.html; server_tokens off;
    resolver 127.0.0.11 ipv6=off valid=5s;
    access_log off; error_log /dev/stderr warn; client_max_body_size 128m; client_body_timeout 120s;
    add_header X-Content-Type-Options nosniff always; add_header Referrer-Policy no-referrer always;
    add_header Cache-Control no-store always; {security}
    add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self' {id_origin}; frame-src {id_origin}{" " + asset if asset else ""}; img-src 'self' data: blob:; worker-src 'self' blob:; font-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self' {id_origin}" always;
    location /core-api/ {{ {proxy(core)} rewrite ^/core-api/(.*)$ /$1 break; proxy_request_buffering off; }}
    location /assets/ {{ try_files $uri =404; }}
    location = /console-config.json {{ try_files $uri =404; }}
    {erp_location}
    location /api/ {{ return 404; }}
    {tiles}
    location /map/ {{ return 404; }}
    location = /healthz {{ access_log off; return 200 'ok'; }}
    location / {{ try_files $uri $uri/ /index.html; }}
}}
{isolated}"""


def render(c, root: Path):
    check_secrets(root, c)
    generation = root / "config/generated"
    generation.mkdir(parents=True, exist_ok=True, mode=0o700)
    private(generation, directory=True)
    private_state = json.loads((root / "state/identity.json").read_text())
    if private_state["project"] != c["PROJECT"]:
        raise ConfigurationError("Compose project identity неизменяема. Создайте отдельный workspace")
    services, volumes, networks = (
        {},
        {},
        {
            "edge": {},
            "core-db": {"internal": True},
            "identity-db": {"internal": True},
            "erp-db": {"internal": True},
        },
    )
    document = {
        "name": c["PROJECT"],
        "services": services,
        "volumes": volumes,
        "networks": networks,
        "secrets": {
            name: {"file": str(root / "secrets" / name)}
            for name in ("core-db-bootstrap", "keycloak-db-bootstrap", "erp-db")
        },
    }

    def secret(name):
        return (root / "secrets" / name).read_text().rstrip("\r\n")

    def envfile(name, values):
        path = generation / (name + ".env")
        write(path, "".join(f"{key}={literal_env(value)}\n" for key, value in values.items()))
        return str(path)

    def database(name, db, user, password, network, app_password=None):
        volumes[name] = {"labels": {"io.xarionix.workspace": private_state["id"]}}
        value = {
            "image": POSTGRES,
            "restart": "unless-stopped",
            "networks": [network],
            "environment": {
                "POSTGRES_USER": user,
                "POSTGRES_DB": db,
                "POSTGRES_PASSWORD_FILE": "/run/secrets/" + password,
                "POSTGRES_INITDB_ARGS": "--auth-host=scram-sha-256",
            },
            "secrets": [password],
            "volumes": [{"type": "volume", "source": name, "target": "/var/lib/postgresql"}],
            "security_opt": ["no-new-privileges:true"],
            "healthcheck": health(
                [
                    "CMD-SHELL",
                    'pg_isready -h 127.0.0.1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"',
                ]
            ),
        }
        if app_password:
            value["env_file"] = [
                envfile(
                    name,
                    {
                        "APP_USER": "core_app" if name == "postgres" else "keycloak_app",
                        "APP_PASSWORD": secret(app_password),
                    },
                )
            ]
            value["volumes"].append(
                bind(
                    root / "config/postgres-init.sh",
                    "/docker-entrypoint-initdb.d/10-app-user.sh",
                )
            )
        services[name] = value

    def application(name, image, checkout, network):
        value = {
            "image": image or c["PROJECT"] + "/" + name + ":development",
            "restart": "unless-stopped",
            "networks": network,
            "read_only": True,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=64m"],
        }
        if c["MODE"] == "development":
            value["build"] = {"context": str(root.parent / checkout)}
        services[name] = value
        return value

    if not c["CORE_URL"]:
        namespace = "deploy-" + hashlib.sha256(private_state["id"].encode()).hexdigest()[:32]
        for name in COORDINATION_SECRETS:
            path = root / "secrets" / name
            if not path.exists():
                write(path, secrets.token_hex(32))
            private(path)
        password, health_password = (secret(name) for name in COORDINATION_SECRETS)
        if password == health_password or not all(
            len(value) == 64 and all(char in "0123456789abcdef" for char in value)
            for value in (password, health_password)
        ):
            raise ConfigurationError("Некорректные credentials coordination")
        valkey = generation / "valkey.conf"
        write(
            valkey,
            f"""bind 0.0.0.0
protected-mode yes
port 6379
save ""
appendonly no
dir /tmp
maxmemory 128mb
maxmemory-policy noeviction
maxclients 160
timeout 30
tcp-keepalive 15
slowlog-log-slower-than -1
acllog-max-len 0
latency-monitor-threshold 0
loglevel warning
enable-debug-command no
enable-protected-configs no
user default off
user core on #{hashlib.sha256(password.encode()).hexdigest()} ~xarionix:{namespace}:v1:* -@all +ping +time +get +set +del +eval +client|setinfo
user health on #{hashlib.sha256(health_password.encode()).hexdigest()} -@all +ping +client|setinfo
""",
            0o644,
        )
        networks["coordination"] = {"internal": True}
        services["coordination"] = {
            "image": "valkey/valkey:9.2.2-alpine3.25@sha256:ae04a5023e8dcdcf6aee74542ca38e1e55769bad888e7b2fb99c232b6a63b21a",
            "user": "10001:10001",
            "command": ["valkey-server", "/etc/xarionix/valkey.conf"],
            "env_file": [envfile("coordination", {"VALKEYCLI_AUTH": health_password})],
            "volumes": [bind(valkey, "/etc/xarionix/valkey.conf")],
            "networks": ["coordination"],
            "read_only": True,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "restart": "unless-stopped",
            "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=16m"],
            "ulimits": {"core": 0},
            "mem_limit": "192m",
            "memswap_limit": "192m",
            "pids_limit": 32,
            "healthcheck": health(["CMD", "valkey-cli", "-e", "--user", "health", "ping"]),
        }
        database(
            "postgres",
            "xarionix_core",
            "core_bootstrap",
            "core-db-bootstrap",
            "core-db",
            "core-db-app",
        )
        common = {
            "XARIONIX_ENVIRONMENT": "development" if c["MODE"] == "development" else "production",
            "XARIONIX_KEYCLOAK_MODE": c["KEYCLOAK_MODE"],
            "XARIONIX_INSTALL_LANGUAGE": c["LANGUAGE"],
            **(
                {
                    "XARIONIX_CUSTOM_ASSET_ORIGIN": c["CUSTOM_ASSET_ORIGIN"],
                    "XARIONIX_CUSTOM_WEB_ORIGIN": c["WEB_ORIGIN"],
                    "XARIONIX_CUSTOM_MODULES": json.dumps(
                        c["CUSTOM_MODULES"].split(","), separators=(",", ":")
                    ),
                }
                if c["CUSTOM_ASSET_ORIGIN"]
                else {}
            ),
            "XARIONIX_PUBLIC_URL": c["WEB_ORIGIN"],
            "XARIONIX_OIDC_ISSUER": c["OIDC_ISSUER"],
            "XARIONIX_OIDC_AUDIENCE": "xarionix-core",
            "XARIONIX_ADMIN_ACR_VALUES": '["urn:xarionix:mfa"]',
            "XARIONIX_CORE_WORKERS": c["CORE_WORKERS"],
            "XARIONIX_DB_CONNECTION_BUDGET": c["DB_CONNECTION_BUDGET"],
            "XARIONIX_COORDINATION_HOST": "coordination",
            "XARIONIX_COORDINATION_NAMESPACE": namespace,
            "XARIONIX_COORDINATION_PASSWORD": password,
            "XARIONIX_DB_HOST": "postgres",
            "XARIONIX_DB_NAME": "xarionix_core",
            "XARIONIX_DB_USER": "core_app",
            "XARIONIX_DB_PASSWORD": secret("core-db-app"),
        }
        if c["KEYCLOAK_MODE"] == "managed":
            common["XARIONIX_OIDC_BACKCHANNEL"] = "http://keycloak:8080/realms/xarionix"
        core = application("core", c["CORE_IMAGE"], "xarionix-core", ["core-db", "edge", "coordination"])
        core["user"] = "10001:10001"
        core["env_file"] = [envfile("core", common)]
        core["volumes"] = [
            {
                "type": "volume",
                "source": "packages",
                "target": "/var/lib/xarionix/packages",
            }
        ]
        volumes["packages"] = {"labels": {"io.xarionix.workspace": private_state["id"]}}
        core["healthcheck"] = health(
            [
                "CMD",
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=4)",
            ]
        )
        core["depends_on"] = {
            "migrate": {"condition": "service_completed_successfully"},
            "coordination": {"condition": "service_healthy"},
        }
        services["migrate"] = {
            k: v
            for k, v in core.items()
            if k not in {"build", "healthcheck", "depends_on", "restart", "volumes"}
        }
        services["migrate"] |= {
            "command": ["alembic", "upgrade", "head"],
            "networks": ["core-db"],
            "env_file": [
                envfile(
                    "migrate",
                    {
                        key: value
                        for key, value in common.items()
                        if not key.startswith("XARIONIX_COORDINATION_")
                    },
                )
            ],
            "depends_on": {"postgres": {"condition": "service_healthy"}},
        }
    if c["KEYCLOAK_MODE"] == "managed":
        database(
            "keycloak-postgres",
            "keycloak",
            "keycloak_bootstrap",
            "keycloak-db-bootstrap",
            "identity-db",
            "keycloak-db-app",
        )
        write(generation / "realm.json", json.dumps(realm(c)), 0o644)
        services["keycloak"] = {
            "image": KEYCLOAK,
            "command": ["start", "--import-realm"],
            "restart": "unless-stopped",
            "environment": {
                "KC_DB": "postgres",
                "KC_DB_URL": "jdbc:postgresql://keycloak-postgres:5432/keycloak",
                "KC_DB_USERNAME": "keycloak_app",
                "KC_HOSTNAME": c["KEYCLOAK_ORIGIN"],
                "KC_HOSTNAME_STRICT": "true",
                "KC_HTTP_ENABLED": "true",
                "KC_HEALTH_ENABLED": "true",
                "KC_BOOTSTRAP_ADMIN_USERNAME": "bootstrap-admin",
                "KC_PROXY_HEADERS": "xforwarded",
            },
            "env_file": [
                envfile(
                    "keycloak",
                    {
                        "KC_DB_PASSWORD": secret("keycloak-db-app"),
                        "KC_BOOTSTRAP_ADMIN_PASSWORD": secret("keycloak-admin"),
                    },
                )
            ],
            "networks": ["edge", "identity-db"],
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "tmpfs": ["/tmp:rw,nosuid,nodev,size=128m"],
            "volumes": [bind(generation / "realm.json", "/opt/keycloak/data/import/xarionix.json")],
            "depends_on": {"keycloak-postgres": {"condition": "service_healthy"}},
            "healthcheck": health(
                [
                    "CMD",
                    "/bin/bash",
                    "-ec",
                    "{ printf 'GET /health/ready HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n' >&0; grep -q '200 OK'; } 0<>/dev/tcp/127.0.0.1/9000",
                ]
            ),
        }
        services["keycloak"]["healthcheck"] |= {"start_period": "60s", "retries": 60}
        if c["MODE"] == "development":
            services["keycloak"]["ports"] = [f"127.0.0.1:{urlsplit(c['KEYCLOAK_ORIGIN']).port or 80}:8080"]
        if "core" in services:
            services["core"]["depends_on"]["keycloak"] = {"condition": "service_healthy"}
    if c["ERP_ENABLED"] == "true" and not c["ERP_URL"]:
        if not c["ERP_DATABASE_HOST"]:
            database("erp-postgres", "xarionix_erp", "erp_app", "erp-db", "erp-db")
        volumes["erp-redis"] = {"labels": {"io.xarionix.workspace": private_state["id"]}}
        redisconf = f"bind 0.0.0.0\nprotected-mode yes\nrequirepass {secret('erp-redis')}\nappendonly yes\nloglevel warning\n"
        write(generation / "redis.conf", redisconf, 0o644)
        services["erp-redis"] = {
            "image": REDIS,
            "command": ["redis-server", "/etc/redis/redis.conf"],
            "networks": ["erp-db"],
            "volumes": [
                bind(generation / "redis.conf", "/etc/redis/redis.conf"),
                {"type": "volume", "source": "erp-redis", "target": "/data"},
            ],
            "healthcheck": health(
                [
                    "CMD-SHELL",
                    "REDISCLI_AUTH=$$(sed -n 's/^requirepass //p' /etc/redis/redis.conf) redis-cli ping | grep -q PONG",
                ]
            ),
        }
        erp = application("erp", c["ERP_IMAGE"], "xarionix-erp", ["edge", "erp-db"])
        erp["user"] = "10001:10001"
        values = {
            "HOST": "0.0.0.0",
            "PORT": "3000",
            "POSTGRES_USER": c["ERP_DATABASE_USER"] or "erp_app",
            "POSTGRES_PASSWORD": secret("erp-db"),
            "POSTGRES_DB": c["ERP_DATABASE_NAME"] or "xarionix_erp",
            "REDIS_HOST": "erp-redis",
            "REDIS_PORT": "6379",
            "REDIS_DB": "0",
            "REDIS_PASSWORD": secret("erp-redis"),
            "JWT_SECRET": secret("erp-jwt"),
            "JWT_ALGORITHM": "HS256",
            "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": "15",
            "REFRESH_TOKEN_EXPIRE_DAYS": "30",
            "REFRESH_COOKIE_NAME": "xarionix_erp_legacy",
            "COOKIE_SECURE": "false" if c["MODE"] == "development" else "true",
            "SYSTEM_ADMIN_USERNAME": "operator",
            "SYSTEM_ADMIN_PASSWORD": secret("erp-admin"),
            "PLATFORM_OIDC_ENABLED": "true",
            "PLATFORM_DEVELOPMENT": "true" if c["MODE"] == "development" else "false",
            "PLATFORM_CORE_API": (c["CORE_URL"] or c["WEB_ORIGIN"] + "/core-api") + "/api/v1",
            "PLATFORM_OIDC_ISSUER": c["OIDC_ISSUER"],
            "PLATFORM_OIDC_CLIENT_ID": c["CLIENT_ID"],
            "PLATFORM_CORE_INTERNAL": "false" if c["CORE_URL"] else "true",
            "PLATFORM_MANAGED_TRANSPORT": "true" if c["KEYCLOAK_MODE"] == "managed" else "false",
            "MAP_TILES_ENABLED": c["MAP_ENABLED"],
            "MAP_TILES_SIGNING_SECRET": secret("map-signing"),
        }
        values["DATABASE_URL"] = (
            f"postgresql+psycopg://{values['POSTGRES_USER']}:{quote(values['POSTGRES_PASSWORD'], safe='')}@{c['ERP_DATABASE_HOST'] or 'erp-postgres'}:{c['ERP_DATABASE_PORT']}/{values['POSTGRES_DB']}"
        )
        if c["ERP_DATABASE_HOST"] and c["MODE"] != "development":
            values["DATABASE_URL"] += "?sslmode=verify-full&sslrootcert=system"
        erp["env_file"] = [envfile("erp", values)]
        erp["healthcheck"] = health(
            [
                "CMD",
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3000/health', timeout=4)",
            ]
        )
        erp["depends_on"] = {"erp-redis": {"condition": "service_healthy"}}
        if "erp-postgres" in services:
            erp["depends_on"]["erp-postgres"] = {"condition": "service_healthy"}
    if c["MAP_ENABLED"] == "true":
        proxy = application(
            "map-proxy",
            c["MAP_IMAGE"],
            "xarionix-erp/infrastructure/map-proxy",
            ["edge"],
        )
        proxy.pop("read_only")
        # The existing Nginx entrypoint renders its template and then drops the
        # worker UID/GID. Grant only the capabilities needed for those steps.
        proxy["cap_add"] = ["CHOWN", "SETUID", "SETGID"]
        proxy["healthcheck"] = health(
            ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
        )
        proxy["environment"] = {
            "MAP_TILES_CACHE_SIZE": "2g",
            "MAP_TILES_CACHE_TTL": "12h",
            "MAP_TILES_CACHE_INACTIVE": "7d",
            "MAP_TILES_RPS": "28",
        }
        proxy["env_file"] = [
            envfile(
                "map",
                {
                    "YANDEX_TILES_API_KEY": secret("map-provider-key"),
                    "MAP_TILES_SIGNING_SECRET": secret("map-signing"),
                },
            )
        ]
    web = application("web", c["WEB_IMAGE"], "xarionix-web", ["edge"])
    web["user"] = "101:101"
    if "build" in web:
        web["build"]["dockerfile"] = "deploy/web/Dockerfile"
    web["volumes"] = [
        bind(generation / "nginx.conf", "/etc/nginx/conf.d/default.conf"),
        bind(
            generation / "console-config.json",
            "/usr/share/nginx/html/console-config.json",
        ),
    ]
    web["tmpfs"] = [
        "/tmp:rw,noexec,nosuid,nodev,size=64m",
        "/var/cache/nginx:rw,nosuid,nodev,size=32m,uid=101,gid=101,mode=0750",
        "/run:rw,nosuid,nodev,size=1m,uid=101,gid=101,mode=0750",
    ]
    web["ports"] = [
        f"{'127.0.0.1' if c['MODE'] == 'development' else '0.0.0.0'}:{urlsplit(c['WEB_ORIGIN']).port or (80 if c['MODE'] == 'development' else 443)}:8080"
    ]
    if c["CUSTOM_ASSET_ORIGIN"] and c["MODE"] == "development":
        web["ports"].append(f"127.0.0.1:{urlsplit(c['CUSTOM_ASSET_ORIGIN']).port}:8081")
    web["healthcheck"] = health(
        ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
        if c["MODE"] == "development"
        else ["CMD", "nginx", "-t"]
    )
    web["depends_on"] = {
        name: {"condition": "service_healthy"} for name in ("core", "erp") if name in services
    }
    write(generation / "nginx.conf", nginx(c), 0o644)
    write(
        generation / "console-config.json",
        json.dumps(
            {
                "development": c["MODE"] == "development",
                **({"customAssetOrigin": c["CUSTOM_ASSET_ORIGIN"]} if c["CUSTOM_ASSET_ORIGIN"] else {}),
                "coreApi": "/core-api/api/v1",
                "coreHealth": "/core-api",
                "issuer": c["OIDC_ISSUER"],
                "clientId": c["CLIENT_ID"],
                "mfaAcr": "urn:xarionix:mfa",
                "maxPackageBytes": 134217728,
                "erpEnabled": c["ERP_ENABLED"] == "true",
            }
        ),
        0o644,
    )
    if c["MODE"] != "development":
        write(generation / "web.crt", Path(c["TLS_CERT"]).read_bytes(), 0o444)
        write(generation / "web.key", Path(c["TLS_KEY"]).read_bytes(), 0o444)
        web["volumes"] += [
            bind(generation / "web.crt", "/tls/web.crt"),
            bind(generation / "web.key", "/tls/web.key"),
        ]
        if c["KEYCLOAK_MODE"] == "managed":
            identity = urlsplit(c["KEYCLOAK_ORIGIN"])
            write(
                generation / "identity.conf",
                f"""server {{
    listen 8080 ssl; server_name {identity.hostname};
    ssl_certificate /tls/identity.crt; ssl_certificate_key /tls/identity.key;
    ssl_protocols TLSv1.2 TLSv1.3; server_tokens off;
    add_header Strict-Transport-Security "max-age=31536000" always;
    resolver 127.0.0.11 ipv6=off valid=5s;
    access_log off; client_max_body_size 2m;
    location / {{
        set $identity_upstream http://keycloak:8080;
        proxy_pass $identity_upstream;
        proxy_set_header Host {identity.netloc};
        proxy_set_header X-Forwarded-Host {identity.netloc};
        proxy_set_header X-Forwarded-Port {identity.port or 443};
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_connect_timeout 5s;
        proxy_read_timeout 60s;
    }}
}}
""",
                0o644,
            )
            write(
                generation / "identity.crt",
                Path(c["KEYCLOAK_TLS_CERT"]).read_bytes(),
                0o444,
            )
            write(
                generation / "identity.key",
                Path(c["KEYCLOAK_TLS_KEY"]).read_bytes(),
                0o444,
            )
            web["volumes"] += [
                bind(generation / "identity.conf", "/etc/nginx/conf.d/identity.conf"),
                bind(generation / "identity.crt", "/tls/identity.crt"),
                bind(generation / "identity.key", "/tls/identity.key"),
            ]
    for service in services.values():
        service["labels"] = {
            "io.xarionix.workspace": private_state["id"],
            "io.xarionix.configuration": hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest(),
        }
        service["logging"] = {
            "driver": "local",
            "options": {"max-size": "10m", "max-file": "3"},
        }
    write(root / "compose.yaml", json.dumps(document, indent=2))
    return document
