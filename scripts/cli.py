"""Рабочий CLI orchestration. stdout/stderr дочерних команд не публикуются."""

import argparse
import getpass
import hashlib
import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import runtime, settings
from .settings import ROOT, ConfigurationError, initialize, load, read_env, write
from .topology import render

TEXT = {
    "docker": (
        "Docker Engine или Compose недоступен",
        "Docker Engine or Compose is unavailable",
    ),
    "confirm": ("Для операции требуется --yes", "This operation requires --yes"),
    "disk": (
        "Недостаточно места на диске Docker. Увеличьте диск или удалите остатки своих завершённых тестов",
        "Insufficient Docker disk space. Extend the disk or remove your completed test resources",
    ),
    "ready": ("Платформа готова", "Platform ready"),
    "missing": ("Выполните ./xarionix init", "Run ./xarionix init"),
}


def message(key, c):
    return TEXT[key][c.get("LANGUAGE", "ru") == "en"]


def command(argv, *, root=ROOT, timeout=600, data=None):
    try:
        result = subprocess.run(
            argv,
            cwd=root,
            input=data,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ConfigurationError("Команда недоступна или истёк timeout: " + argv[0]) from None
    if result.returncode:
        text = (result.stdout + result.stderr).lower()
        code = next(
            (
                name
                for name, marker in (
                    ("disk_full", b"no space left"),
                    ("port_conflict", b"port is already allocated"),
                    ("permission_denied", b"permission denied"),
                    ("image_missing", b"manifest unknown"),
                    ("unhealthy", b"unhealthy"),
                )
                if marker in text
            ),
            "command_failed",
        )
        raise ConfigurationError(f"{argv[0]}: {code}, exit={result.returncode}")
    return result.stdout


def compose(c, argv, *, root=ROOT, timeout=600, data=None):
    # Explicit file/project eliminate inherited COMPOSE_FILE/PROJECT_NAME surprises.
    return command(
        [
            "docker",
            "compose",
            "--project-name",
            c["PROJECT"],
            "--file",
            str(root / "compose.yaml"),
            *argv,
        ],
        root=root,
        timeout=timeout,
        data=data,
    )


def verify_ownership(c, *, root=ROOT):
    identity = json.loads((root / "state/identity.json").read_text())["id"]
    identifiers = (
        command(
            [
                "docker",
                "ps",
                "--all",
                "--quiet",
                "--filter",
                "label=com.docker.compose.project=" + c["PROJECT"],
            ],
            root=root,
        )
        .decode()
        .split()
    )
    for identifier in identifiers:
        labels = json.loads(
            command(
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{json .Config.Labels}}",
                    identifier,
                ],
                root=root,
            )
        )
        if labels.get("io.xarionix.workspace") != identity:
            raise ConfigurationError("Compose project занят контейнерами другой workspace identity")
    document = json.loads((root / "compose.yaml").read_text())
    for volume in document.get("volumes", {}):
        name = c["PROJECT"] + "_" + volume
        result = subprocess.run(
            ["docker", "volume", "inspect", "--format", "{{json .Labels}}", name],
            capture_output=True,
            check=False,
        )
        if result.returncode and b"no such volume" in result.stderr.lower():
            continue
        if (
            result.returncode
            or (json.loads(result.stdout or b"null") or {}).get("io.xarionix.workspace") != identity
        ):
            raise ConfigurationError("Named volume не принадлежит данной workspace identity")


def preflight(c, *, root=ROOT, ports=False):
    command(["docker", "info", "--format", "{{.ServerVersion}}"], root=root, timeout=20)
    version = (
        command(["docker", "compose", "version", "--short"], root=root, timeout=20)
        .decode()
        .strip()
        .lstrip("v")
    )
    if tuple(map(int, version.split(".")[:2])) < (2, 24):
        raise ConfigurationError("Требуется Docker Compose 2.24+")
    compose(c, ["config", "-q"], root=root)
    verify_ownership(c, root=root)

    # Probe the Docker filesystem, not only the CLI host (Docker Desktop has its own disk).
    from .topology import POSTGRES

    command(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            POSTGRES,
            "sh",
            "-ec",
            f"test \"$(df -Pk /var/lib/postgresql | tail -1 | awk '{{print $4}}')\" -ge {int(c['MIN_FREE_GIB']) * 1048576}",
        ],
        root=root,
        timeout=180,
    )
    if ports:
        rows = status(c, root=root)
        occupied_by_project = any(row.get("State") == "running" for row in rows)
        if not occupied_by_project:
            for field in ("WEB_ORIGIN", "KEYCLOAK_ORIGIN", "CUSTOM_ASSET_ORIGIN"):
                if not c[field]:
                    continue
                if field == "KEYCLOAK_ORIGIN" and c["KEYCLOAK_MODE"] != "managed":
                    continue
                parsed = urlsplit(c[field])
                with socket.socket() as listener:
                    try:
                        listener.bind(
                            (
                                "127.0.0.1",
                                parsed.port or (443 if parsed.scheme == "https" else 80),
                            )
                        )
                    except OSError:
                        raise ConfigurationError("Порт занят: " + field) from None


def status(c, *, root=ROOT):
    raw = compose(c, ["ps", "--all", "--format", "json"], root=root).decode()
    rows = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines()]
    return [{key: row.get(key) for key in ("Service", "State", "Health", "ExitCode")} for row in rows]


def request(url, *, expected=200, asset=False):
    # urllib verifies HTTPS using the system trust store. No redirects are followed.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=8) as reply:
            if reply.status != expected:
                raise ConfigurationError("HTTP readiness failed")
            return reply.read(262145)
    except urllib.error.HTTPError as error:
        if asset and (
            error.headers.get("Set-Cookie")
            or error.headers.get("Cache-Control") != "no-store"
            or "sandbox" not in error.headers.get("Content-Security-Policy", "")
        ):
            raise ConfigurationError("Неверные заголовки сервиса ресурсов") from None
        if error.code == expected:
            return b""
        raise


def doctor(c, *, root=ROOT):
    checks = {}
    try:
        command(["docker", "info", "--format", "{{.ServerVersion}}"], root=root, timeout=15)
        checks["Docker Engine"] = "READY"
        compose(c, ["config", "-q"], root=root, timeout=20)
        checks["Compose configuration"] = "READY"
        rows = status(c, root=root)
        for row in rows:
            checks[row["Service"]] = (
                "READY"
                if row["Health"] == "healthy" or (row["Service"] == "migrate" and row["ExitCode"] == 0)
                else "FAILED"
                if row["State"] in {"exited", "dead"}
                else "DEGRADED"
            )
    except ConfigurationError:
        if "Docker Engine" not in checks:
            checks["Docker Engine"] = "FAILED"
        else:
            checks["Compose configuration"] = "FAILED"
    for title, url, code in (
        ("Web", c["WEB_ORIGIN"] + "/healthz", 200),
        ("Core API", c["WEB_ORIGIN"] + "/core-api/health/ready", 200),
        ("Core authentication", c["WEB_ORIGIN"] + "/core-api/api/v1/me", 401),
    ):
        try:
            request(url, expected=code)
            checks[title] = "READY"
        except (OSError, ValueError, ConfigurationError):
            checks[title] = "FAILED"
    if c["CUSTOM_ASSET_ORIGIN"]:
        try:
            request(c["CUSTOM_ASSET_ORIGIN"] + "/api/v1/me", expected=404)
            request(c["CUSTOM_ASSET_ORIGIN"] + "/assets/invalid/index.html", expected=404, asset=True)
            checks["Custom UI"] = "READY"
        except (OSError, ValueError, ConfigurationError):
            checks["Custom UI"] = "FAILED"
    try:
        discovery = json.loads(request(c["OIDC_ISSUER"] + "/.well-known/openid-configuration"))
        if discovery["issuer"] != c["OIDC_ISSUER"]:
            raise ConfigurationError("Issuer mismatch")
        checks["OIDC Discovery"] = "READY"
    except (OSError, ValueError, KeyError, ConfigurationError):
        checks["OIDC Discovery"] = "FAILED"
    if c["ERP_ENABLED"] == "true":
        try:
            request(c["WEB_ORIGIN"] + "/api/v1/auth/platform-context", expected=401)
            checks["ERP OIDC authentication"] = "READY"
        except (OSError, ValueError, ConfigurationError):
            checks["ERP OIDC authentication"] = "FAILED"
    else:
        checks["ERP"] = "DISABLED"
    checks["Platform"] = (
        "READY" if all(v not in {"FAILED", "DEGRADED"} for v in checks.values()) else "DEGRADED"
    )
    checks.update(runtime.checks(c, root, command))
    for title, value in checks.items():
        print(f"{title:<28} {value}")
    return checks


def up(c, *, root=ROOT):
    print(
        "Проверка конфигурации и ресурсов"
        if c["LANGUAGE"] == "ru"
        else "Checking configuration and resources",
        flush=True,
    )
    document = render(c, root)
    preflight(c, root=root, ports=True)
    print("Подготовка образов" if c["LANGUAGE"] == "ru" else "Preparing images", flush=True)
    if c["MODE"] == "development":
        compose(c, ["build"], root=root, timeout=2400)
    else:
        compose(c, ["pull"], root=root, timeout=900)
    dependencies = [name for name in document["services"] if name not in {"web", "migrate"}]
    if dependencies:
        print(
            "Запуск сервисов и ожидание readiness"
            if c["LANGUAGE"] == "ru"
            else "Starting services and waiting for readiness",
            flush=True,
        )
        compose(
            c,
            [
                "up",
                "-d",
                "--no-build",
                "--remove-orphans",
                "--wait",
                "--wait-timeout",
                "600",
                *dependencies,
            ],
            root=root,
            timeout=900,
        )
    compose(c, ["run", "--rm", "--no-deps", "web", "nginx", "-t"], root=root)
    # Generated bind files are replaced atomically. Recreate the edge container
    # so it opens the current inodes after a configuration change.
    compose(
        c,
        [
            "up",
            "-d",
            "--no-deps",
            "--force-recreate",
            "--no-build",
            "--wait",
            "--wait-timeout",
            "120",
            "web",
        ],
        root=root,
        timeout=180,
    )
    from .identity import provision

    provision(c, root)
    # Migrate is one-shot. Compose already waits for its successful exit.
    if "migrate" in document["services"]:
        compose(c, ["exec", "-T", "core", "alembic", "current"], root=root)
    if doctor(c, root=root)["Platform"] != "READY":
        raise ConfigurationError("Сервисы запущены, но doctor выявил проблему")
    print(message("ready", c), c["WEB_ORIGIN"])


def backup(c, *, root=ROOT, resume=True):
    """Logical consistent dumps with service writers stopped. All output stays private."""
    verify_ownership(c, root=root)
    document = json.loads((root / "compose.yaml").read_text())
    target = root / "backups" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + os.urandom(4).hex())
    target.mkdir(parents=True, mode=0o700)
    running = {r["Service"] for r in status(c, root=root) if r["State"] == "running"}
    writers = [name for name in ("core", "erp", "keycloak") if name in running]
    if c["ERP_DATABASE_HOST"]:
        raise ConfigurationError("Для external ERP DB используйте утверждённую DBA процедуру backup")
    compose(c, ["stop", *writers], root=root) if writers else None
    complete = False
    try:
        manifest = {
            "schema_version": 1,
            "project": c["PROJECT"],
            "files": {},
            "packages": {},
        }
        for service, db, user in (
            ("postgres", "xarionix_core", "core_bootstrap"),
            ("keycloak-postgres", "keycloak", "keycloak_bootstrap"),
            ("erp-postgres", "xarionix_erp", "erp_app"),
        ):
            if service not in document["services"]:
                continue
            payload = compose(
                c,
                ["exec", "-T", service, "pg_dump", "-U", user, "-d", db, "-Fc"],
                root=root,
            )
            write(target / (service + ".dump"), payload)
            manifest["files"][service + ".dump"] = hashlib.sha256(payload).hexdigest()
        # CAS and module DBs require their own export, never announce an incomplete backup as complete.
        if "module-postgres" in document["services"]:
            databases = compose(
                c,
                [
                    "exec",
                    "-T",
                    "module-postgres",
                    "psql",
                    "-U",
                    "module_provision",
                    "-d",
                    "postgres",
                    "-Atc",
                    "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres'",
                ],
                root=root,
            )
            if databases.strip():
                raise ConfigurationError("Экспортируйте module data через утверждённые module backup plans")
        if "core" in document["services"]:
            packages = target / "packages"
            packages.mkdir(mode=0o700)
            compose(
                c,
                ["cp", "core:/var/lib/xarionix/packages/.", str(packages)],
                root=root,
                timeout=300,
            )
            for path in packages.rglob("*"):
                if path.is_symlink():
                    raise ConfigurationError("CAS backup содержит ссылку")
                if path.is_file():
                    manifest["packages"][str(path.relative_to(packages))] = hashlib.sha256(
                        path.read_bytes()
                    ).hexdigest()
        for file in (".env",):
            write(target / file, (root / file).read_bytes())
        for path in (root / "secrets").iterdir():
            settings.private(path)
            write(target / "secrets" / path.name, path.read_bytes())
        write(target / "manifest.json", json.dumps(manifest, indent=2))
        complete = True
        print("Backup", target.name)
        return target
    finally:
        if writers and (resume or not complete):
            compose(c, ["start", *writers], root=root)


def restore(c, source: Path, *, root=ROOT):
    """Only into an empty new project. Existing installations are never overwritten."""
    settings.private(source, directory=True)
    settings.private(source / "manifest.json")
    manifest = json.loads((source / "manifest.json").read_text())
    if manifest["schema_version"] != 1 or manifest["project"] == c["PROJECT"]:
        raise ConfigurationError("Restore требует новый workspace/project")
    allowed = {"postgres.dump", "keycloak-postgres.dump", "erp-postgres.dump"}
    for name, digest in manifest["files"].items():
        if (
            name not in allowed
            or (source / name).is_symlink()
            or hashlib.sha256((source / name).read_bytes()).hexdigest() != digest
        ):
            raise ConfigurationError("Backup integrity failed")
    if status(c, root=root):
        raise ConfigurationError("Restore разрешён только в чистый Compose project")
    if command(
        [
            "docker",
            "volume",
            "ls",
            "--quiet",
            "--filter",
            "label=com.docker.compose.project=" + c["PROJECT"],
        ],
        root=root,
    ).strip():
        raise ConfigurationError("Compose project уже имеет volumes. Для restore нужен новый project")
    for name, digest in manifest.get("packages", {}).items():
        path = source / "packages" / name
        if (
            path.is_symlink()
            or ".." in Path(name).parts
            or Path(name).is_absolute()
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise ConfigurationError("CAS backup integrity failed")
    document = json.loads((root / "compose.yaml").read_text())
    databases = [
        name for name in ("postgres", "keycloak-postgres", "erp-postgres") if name in document["services"]
    ]
    if set(manifest["files"]) != {name + ".dump" for name in databases}:
        raise ConfigurationError("Состав баз в копии не совпадает с целевой установкой")
    if "core" in document["services"]:
        packages = source / "packages"
        settings.private(packages, directory=True)
        files = set()
        for path in packages.rglob("*"):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ConfigurationError("CAS backup содержит неподдерживаемый тип файла")
            if path.is_file():
                files.add(str(path.relative_to(packages)))
        if files != set(manifest.get("packages", {})):
            raise ConfigurationError("Не совпадает состав CAS backup")
    secret_paths = [source / "secrets" / name for name in settings.SECRET_NAMES]
    for path in secret_paths:
        settings.private(path)
    for path in secret_paths:
        write(root / "secrets" / path.name, path.read_bytes())
    document = render(c, root)
    # Provision the standard roles in fresh volumes, then restore only their own databases.
    databases = [
        name for name in ("postgres", "keycloak-postgres", "erp-postgres") if name in document["services"]
    ]
    compose(c, ["up", "-d", "--wait", *databases], root=root)
    for service, db, user in (
        ("postgres", "xarionix_core", "core_bootstrap"),
        ("keycloak-postgres", "keycloak", "keycloak_bootstrap"),
        ("erp-postgres", "xarionix_erp", "erp_app"),
    ):
        if service + ".dump" in manifest["files"]:
            compose(
                c,
                [
                    "exec",
                    "-T",
                    service,
                    "pg_restore",
                    "-U",
                    user,
                    "-d",
                    db,
                    "--clean",
                    "--if-exists",
                    "--exit-on-error",
                    "--single-transaction",
                ],
                root=root,
                data=(source / (service + ".dump")).read_bytes(),
            )
    if "core" in document["services"]:
        compose(
            c,
            ["build", "core"] if c["MODE"] == "development" else ["pull", "core"],
            root=root,
            timeout=1800,
        )
        compose(c, ["create", "core"], root=root)
        compose(
            c,
            ["cp", str(source / "packages") + "/.", "core:/var/lib/xarionix/packages"],
            root=root,
        )
    print("Restore завершён. Выполните up и проверьте doctor")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Xarionix deployment")
    parser.add_argument(
        "command",
        choices=(
            "init",
            "render",
            "up",
            "down",
            "restart",
            "status",
            "logs",
            "doctor",
            "upgrade",
            "backup",
            "restore",
        ),
    )
    parser.add_argument("service", nargs="?")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "init":
            supplied = {}
            if args.non_interactive:
                if args.env_file is None:
                    raise ConfigurationError("Укажите --env-file с основной конфигурацией")
                c = settings.DEFAULTS | read_env(args.env_file)
            elif (ROOT / ".env").exists():
                c = load()
            else:
                print("1) Русский\n2) English")
                lang = "en" if input("Choice / Выбор [1]: ").strip() == "2" else "ru"
                c = settings.DEFAULTS | {"LANGUAGE": lang}
                questions = (
                    (
                        "MODE",
                        "Режим development/staging/production",
                        "Mode development/staging/production",
                    ),
                    (
                        "KEYCLOAK_MODE",
                        "Keycloak managed/external",
                        "Keycloak managed/external",
                    ),
                    ("ERP_ENABLED", "Включить ERP true/false", "Enable ERP true/false"),
                    (
                        "MAP_ENABLED",
                        "Включить карту true/false",
                        "Enable map true/false",
                    ),
                    ("WEB_ORIGIN", "Web origin", "Web origin"),
                    ("KEYCLOAK_ORIGIN", "Keycloak origin", "Keycloak origin"),
                    (
                        "MODULE_RUNTIME_ENABLED",
                        "Настраивать Linux rootless runtime true/false",
                        "Configure Linux rootless runtime true/false",
                    ),
                    (
                        "STORAGE_BACKEND",
                        "Module storage postgresql/sqlite/disabled",
                        "Module storage postgresql/sqlite/disabled",
                    ),
                )
                for key, ru, en in questions:
                    value = input(f"{en if lang == 'en' else ru} [{c[key]}]: ").strip()
                    c[key] = value or c[key]
                if c["ERP_ENABLED"] == "true":
                    prompt = (
                        "Использовать существующую ERP PostgreSQL (true/false) [false]: ",
                        "Use an existing ERP PostgreSQL (true/false) [false]: ",
                    )
                    use_existing = input(prompt[lang == "en"]).strip() or "false"
                    if use_existing not in {"true", "false"}:
                        raise ConfigurationError("Expected true/false")
                    if use_existing == "true":
                        for suffix in ("HOST", "NAME", "USER", "PORT"):
                            key = "ERP_DATABASE_" + suffix
                            c[key] = input(f"{key} [{c[key]}]: ").strip() or c[key]
                        approval = (
                            "Подтвердите резервную копию и обновление схемы ERP (true): ",
                            "Confirm ERP backup and schema upgrade (true): ",
                        )
                        c["ERP_EXISTING_DATA_APPROVED"] = input(approval[lang == "en"]).strip()
                        if c["ERP_EXISTING_DATA_APPROVED"] != "true":
                            raise ConfigurationError("ERP schema upgrade approval required")
                        if not (ROOT / "secrets/erp-db").exists():
                            supplied["erp-db"] = getpass.getpass(
                                "ERP PostgreSQL password: " if lang == "en" else "Пароль ERP PostgreSQL: "
                            )
                if c["MAP_ENABLED"] == "true":
                    c["MAP_KEY_CONFIGURED"] = "true"
                    if not (ROOT / "secrets/map-provider-key").exists():
                        supplied["map-provider-key"] = getpass.getpass(
                            "Map provider key: " if lang == "en" else "Ключ картографического провайдера: "
                        )
                if c["MODULE_RUNTIME_ENABLED"] == "true":
                    label = (
                        "Local rootless socket (optional)"
                        if lang == "en"
                        else "Локальный rootless сокет (необязательно)"
                    )
                    c["RUNTIME_SOCKET"] = input(label + ": ").strip()
                    if c["RUNTIME_SOCKET"]:
                        c["RUNTIME_ENGINE_ID"] = input("Docker Engine ID: ").strip()
                        c["RUNTIME_HOST_ID"] = input("Deployment Host UUID: ").strip()
                        if c["STORAGE_BACKEND"] == "postgresql":
                            c["RUNTIME_POSTGRES_IMAGE"] = input("PostgreSQL policy image digest: ").strip()
                if c["KEYCLOAK_MODE"] == "external":
                    c["OIDC_ISSUER"] = input("OIDC issuer HTTPS: ").strip()
                else:
                    c["OIDC_ISSUER"] = c["KEYCLOAK_ORIGIN"] + "/realms/xarionix"
                if c["MODE"] != "development":
                    keys = ["CORE_IMAGE", "WEB_IMAGE", "TLS_CERT", "TLS_KEY"]
                    if c["ERP_ENABLED"] == "true":
                        keys.append("ERP_IMAGE")
                    if c["MAP_ENABLED"] == "true":
                        keys.append("MAP_IMAGE")
                    if c["KEYCLOAK_MODE"] == "managed":
                        keys.extend(("KEYCLOAK_TLS_CERT", "KEYCLOAK_TLS_KEY"))
                    for key in keys:
                        c[key] = input(key + ": ").strip()
            initialize(c, supplied=supplied)
            render(c, ROOT)
            print("Конфигурация готова" if c["LANGUAGE"] == "ru" else "Configuration ready")
            return
        c = load()
        if args.command == "render":
            render(c, ROOT)
        elif args.command == "up":
            up(c)
        elif args.command == "down":
            verify_ownership(c)
            compose(c, ["down", "--remove-orphans"])
        elif args.command == "restart":
            verify_ownership(c)
            if args.service == "migrate":
                raise ConfigurationError("Для миграций используйте штатный up или upgrade")
            services = (
                [args.service]
                if args.service
                else [row["Service"] for row in status(c) if row["State"] == "running"]
            )
            if not services:
                raise ConfigurationError("Сервисы не запущены. Выполните up")
            compose(c, ["restart", *services])
            compose(
                c,
                ["up", "-d", "--no-deps", "--no-build", "--wait", "--wait-timeout", "600", *services],
                timeout=900,
            )
            if doctor(c)["Platform"] != "READY":
                raise ConfigurationError("Проверьте doctor")
        elif args.command == "status":
            for row in status(c):
                print(row["Service"], row["State"], row["Health"] or "", row["ExitCode"])
        elif args.command == "doctor":
            if doctor(c)["Platform"] != "READY":
                raise SystemExit(1)
        elif args.command == "logs":
            # Structured safe fields only. Raw Keycloak/SQL messages can contain credentials.
            raw = compose(
                c,
                [
                    "logs",
                    "--no-color",
                    "--no-log-prefix",
                    "--tail",
                    "100",
                    *([args.service] if args.service else []),
                ],
            )
            for line in raw.splitlines():
                try:
                    value = json.loads(line)
                    print(
                        json.dumps(
                            {
                                k: value[k]
                                for k in (
                                    "time",
                                    "level",
                                    "event",
                                    "request_id",
                                    "status",
                                )
                                if k in value
                            },
                            ensure_ascii=False,
                        )
                    )
                except (ValueError, TypeError):
                    continue
        elif args.command in {"backup", "restore", "upgrade"}:
            if not args.yes:
                raise ConfigurationError(message("confirm", c))
            if args.command == "backup":
                backup(c)
            elif args.command == "restore":
                if args.backup is None:
                    raise ConfigurationError("Укажите --backup")
                restore(c, args.backup.resolve())
            else:
                backup(c, resume=False)
                up(c)
    except (ConfigurationError, OSError, ValueError, KeyError) as error:
        print(
            str(error)
            if isinstance(error, ConfigurationError)
            else "Configuration or infrastructure unavailable",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
