"""Операторская конфигурация без выполнения dotenv и без общих service credentials."""

import json
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "MODE": "development",
    "LANGUAGE": "ru",
    "PROJECT": "xarionix",
    "KEYCLOAK_MODE": "managed",
    "ERP_ENABLED": "false",
    "MAP_ENABLED": "false",
    "MODULE_RUNTIME_ENABLED": "false",
    "STORAGE_BACKEND": "postgresql",
    "RUNTIME_SOCKET": "",
    "RUNTIME_ENGINE_ID": "",
    "RUNTIME_HOST_ID": "",
    "RUNTIME_POSTGRES_IMAGE": "",
    "CUSTOM_ASSET_ORIGIN": "",
    "CUSTOM_MODULES": "",
    "WEB_ORIGIN": "http://localhost:4200",
    "KEYCLOAK_ORIGIN": "http://localhost:8090",
    "OIDC_ISSUER": "http://localhost:8090/realms/xarionix",
    "CLIENT_ID": "xarionix-browser",
    "CORE_URL": "",
    "CORE_WORKERS": "1",
    "DB_CONNECTION_BUDGET": "20",
    "ERP_URL": "",
    "ERP_DATABASE_HOST": "",
    "ERP_DATABASE_NAME": "",
    "ERP_DATABASE_USER": "",
    "ERP_DATABASE_PORT": "5432",
    "ERP_EXISTING_DATA_APPROVED": "false",
    "CORE_IMAGE": "",
    "WEB_IMAGE": "",
    "ERP_IMAGE": "",
    "MAP_IMAGE": "",
    "TLS_CERT": "",
    "TLS_KEY": "",
    "KEYCLOAK_TLS_CERT": "",
    "KEYCLOAK_TLS_KEY": "",
    "MIN_FREE_GIB": "12",
    "MAP_KEY_CONFIGURED": "false",
}
SECRET_NAMES = (
    "core-db-bootstrap",
    "core-db-app",
    "keycloak-db-bootstrap",
    "keycloak-db-app",
    "keycloak-admin",
    "erp-db",
    "erp-redis",
    "erp-jwt",
    "erp-admin",
    "map-signing",
    "map-provider-key",
)


COORDINATION_SECRETS = ("coordination-core", "coordination-health")


class ConfigurationError(Exception):
    pass


def private(path: Path, *, directory=False):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) if directory else not stat.S_ISREG(info.st_mode)) or (
        info.st_uid != os.getuid() or info.st_mode & 0o077
    ):
        raise ConfigurationError("Небезопасные права или тип файла: " + path.name)


def write(path: Path, content: str | bytes, mode=0o600):
    if path.is_symlink():
        raise ConfigurationError("Символическая ссылка запрещена: " + path.name)
    raw = content.encode() if isinstance(content, str) else content
    if path.is_file() and path.read_bytes() == raw and stat.S_IMODE(path.stat().st_mode) == mode:
        return
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def read_env(path: Path) -> dict[str, str]:
    result = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if not sep or not name.startswith("XARIONIX_") or name[9:] not in DEFAULTS or name[9:] in result:
            raise ConfigurationError("Неизвестная, повторная или некорректная строка конфигурации")
        if any(c in value for c in "\r\n\x00$`\\\"'"):
            raise ConfigurationError("Недопустимое значение настройки: " + name)
        result[name[9:]] = value
    return result


def origin(value: str, development: bool):
    parsed = urlsplit(value)
    if (
        parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path
        or not parsed.hostname
        or not re.fullmatch(r"[A-Za-z0-9.-]+", parsed.hostname)
        or (
            parsed.scheme != "https"
            and not (development and parsed.scheme == "http" and parsed.hostname == "localhost")
        )
    ):
        raise ConfigurationError("Укажите HTTPS origin или http://localhost в development")
    _ = parsed.port
    return parsed


def validate(config: dict[str, str]):
    if set(config) != set(DEFAULTS) or config["MODE"] not in {
        "development",
        "staging",
        "production",
    }:
        raise ConfigurationError("Некорректная конфигурация")
    if config["LANGUAGE"] not in {"ru", "en"} or not re.fullmatch(
        r"xarionix[-a-z0-9]{0,40}", config["PROJECT"]
    ):
        raise ConfigurationError("Некорректный язык или имя Compose project")
    try:
        workers, budget = int(config["CORE_WORKERS"]), int(config["DB_CONNECTION_BUDGET"])
        if not (1 <= workers <= 4 and max(4, workers * 2) <= budget <= 60):
            raise ValueError()
    except ValueError:
        raise ConfigurationError("Проверьте CORE_WORKERS и DB_CONNECTION_BUDGET") from None
    for field in (
        "ERP_ENABLED",
        "MAP_ENABLED",
        "MODULE_RUNTIME_ENABLED",
        "ERP_EXISTING_DATA_APPROVED",
        "MAP_KEY_CONFIGURED",
    ):
        if config[field] not in {"true", "false"}:
            raise ConfigurationError("Ожидается true/false: " + field)
    if config["KEYCLOAK_MODE"] not in {"managed", "external"} or config["STORAGE_BACKEND"] not in {
        "postgresql",
        "sqlite",
        "disabled",
    }:
        raise ConfigurationError("Неизвестный профиль")
    if config["RUNTIME_POSTGRES_IMAGE"] and not re.fullmatch(
        r"(?:[a-z0-9][a-z0-9._:/-]*@)?sha256:[0-9a-f]{64}", config["RUNTIME_POSTGRES_IMAGE"]
    ):
        raise ConfigurationError("PostgreSQL policy image требует точный digest")
    runtime = [config[name] for name in ("RUNTIME_SOCKET", "RUNTIME_ENGINE_ID", "RUNTIME_HOST_ID")]
    if any(runtime):
        from uuid import UUID

        path, engine, host = runtime
        if (
            config["MODULE_RUNTIME_ENABLED"] != "true"
            or not Path(path).is_absolute()
            or not re.fullmatch(r"[A-Za-z0-9:-]{8,120}", engine)
            or not host
        ):
            raise ConfigurationError(
                "Укажите отдельный сокет runtime, Docker Engine ID и Deployment Host UUID"
            )
        try:
            UUID(host)
        except ValueError:
            raise ConfigurationError("Некорректный Deployment Host UUID") from None
    development = config["MODE"] == "development"
    web = origin(config["WEB_ORIGIN"], development)
    if config["CUSTOM_ASSET_ORIGIN"] or config["CUSTOM_MODULES"]:
        site = origin(config["CUSTOM_ASSET_ORIGIN"], development)
        if config["CORE_URL"] or not all(
            re.fullmatch(r"[a-z][a-z0-9-]{1,62}", m) for m in config["CUSTOM_MODULES"].split(",")
        ):
            raise ConfigurationError("Укажите разрешённые ID модулей и встроенный Core")
        issuer = urlsplit(config["OIDC_ISSUER"])
        if development:
            if site.scheme != "http" or not site.port or site.port in {web.port, issuer.port}:
                raise ConfigurationError("Нужен отдельный локальный порт ресурсов")
        elif site.hostname in {web.hostname, issuer.hostname} or (site.port or 443) != (web.port or 443):
            raise ConfigurationError("Нужен отдельный HTTPS сайт ресурсов на порту Web")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", config["CLIENT_ID"]):
        raise ConfigurationError("Некорректный browser client ID")
    if config["KEYCLOAK_MODE"] == "managed":
        keycloak = origin(config["KEYCLOAK_ORIGIN"], development)
        if not development and (
            web.hostname == keycloak.hostname or (web.port or 443) != (keycloak.port or 443)
        ):
            raise ConfigurationError("HTTPS требует разные имена Web и Keycloak на одном порту")
        if config["OIDC_ISSUER"] != config["KEYCLOAK_ORIGIN"] + "/realms/xarionix":
            raise ConfigurationError("Managed issuer не совпадает с hostname Keycloak")
    else:
        parsed = urlsplit(config["OIDC_ISSUER"])
        origin(f"{parsed.scheme}://{parsed.netloc}", False)
        if (
            parsed.query
            or parsed.fragment
            or config["OIDC_ISSUER"].endswith("/")
            or ".." in parsed.path.split("/")
        ):
            raise ConfigurationError("Некорректный внешний issuer")
    for field in ("CORE_URL", "ERP_URL"):
        if config[field]:
            origin(config[field], development)
    if config["MAP_ENABLED"] == "true" and (
        config["ERP_ENABLED"] != "true" or config["MAP_KEY_CONFIGURED"] != "true"
    ):
        raise ConfigurationError("Карта требует ERP и ключ провайдера в secrets/map-provider-key")
    if config["ERP_DATABASE_HOST"]:
        if config["ERP_EXISTING_DATA_APPROVED"] != "true":
            raise ConfigurationError(
                "Подключение рабочей ERP DB требует явного согласия на штатный schema upgrade"
            )
        for field in ("ERP_DATABASE_HOST", "ERP_DATABASE_NAME", "ERP_DATABASE_USER"):
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", config[field]):
                raise ConfigurationError("Некорректный внешний ERP PostgreSQL")
    if not 1 <= int(config["ERP_DATABASE_PORT"]) <= 65535 or not 2 <= int(config["MIN_FREE_GIB"]) <= 1024:
        raise ConfigurationError("Некорректный порт или резерв диска")
    if not development:
        for field in (
            ("CORE_IMAGE", "WEB_IMAGE")
            + (("ERP_IMAGE",) if config["ERP_ENABLED"] == "true" and not config["ERP_URL"] else ())
            + (("MAP_IMAGE",) if config["MAP_ENABLED"] == "true" else ())
        ):
            if not re.fullmatch(r"[A-Za-z0-9./_:-]+@sha256:[0-9a-f]{64}", config[field]):
                raise ConfigurationError("Production требует image@sha256: " + field)
        for field in ("TLS_CERT", "TLS_KEY") + (
            ("KEYCLOAK_TLS_CERT", "KEYCLOAK_TLS_KEY") if config["KEYCLOAK_MODE"] == "managed" else ()
        ):
            if not Path(config[field]).is_absolute() or not Path(config[field]).is_file():
                raise ConfigurationError("Отсутствует TLS файл: " + field)


def load(root: Path = ROOT):
    private(root / ".env")
    config = DEFAULTS | read_env(root / ".env")
    validate(config)
    return config


def initialize(config: dict[str, str], root: Path = ROOT, *, supplied: dict[str, str] | None = None):
    validate(config)
    if (root / ".env").exists():
        if load(root) != config:
            raise ConfigurationError("Конфигурация существует. Измените .env явно и выполните render")
        return
    directory = root / "secrets"
    directory.mkdir(mode=0o700, exist_ok=True)
    private(directory, directory=True)
    supplied = supplied or {}
    required = set()
    if config["ERP_DATABASE_HOST"]:
        required.add("erp-db")
    if config["MAP_ENABLED"] == "true":
        required.add("map-provider-key")
    if supplied.keys() - required:
        raise ConfigurationError("Неожиданный параметр секрета")
    for name in sorted(required):
        path = directory / name
        if path.exists():
            private(path)
            if name in supplied:
                raise ConfigurationError("Secret уже существует: " + name)
            verify_secret(
                name, path.read_text().rstrip("\r\n"), external_erp=bool(config["ERP_DATABASE_HOST"])
            )
        elif name not in supplied:
            raise ConfigurationError("Предоставьте приватный файл secrets/" + name)
        else:
            verify_secret(name, supplied[name], external_erp=bool(config["ERP_DATABASE_HOST"]))
    for name in SECRET_NAMES:
        path = directory / name
        if path.exists():
            private(path)
        else:
            write(path, supplied.get(name) or secrets.token_hex(32))
    state = root / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    if not (state / "identity.json").exists():
        import uuid

        write(
            state / "identity.json",
            json.dumps({"id": str(uuid.uuid4()), "project": config["PROJECT"]}),
        )
    write(
        root / ".env",
        "".join(f"XARIONIX_{key}={value}\n" for key, value in config.items()),
    )


def verify_secret(name: str, value: str, *, external_erp=False):
    if name == "map-provider-key":
        valid = re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value)
    else:
        minimum = 1 if name == "erp-db" and external_erp else 24
        valid = minimum <= len(value) <= 1024 and all(ch.isprintable() for ch in value)
    if not valid:
        raise ConfigurationError("Проверьте secret: " + name)


def check_secrets(root: Path, config):
    private(root / "secrets", directory=True)
    for name in SECRET_NAMES:
        path = root / "secrets" / name
        private(path)
        if path.stat().st_size > 4096:
            raise ConfigurationError("Проверьте secret: " + name)
        verify_secret(name, path.read_text().rstrip("\r\n"), external_erp=bool(config["ERP_DATABASE_HOST"]))
