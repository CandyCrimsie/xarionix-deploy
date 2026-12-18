"""Read-only preflight for an explicitly selected local runtime daemon."""

import json
import os
import stat
import sys
from pathlib import Path

from .settings import ConfigurationError


def checks(config, root, command):
    enabled = config["MODULE_RUNTIME_ENABLED"] == "true"
    unavailable = "NOT CONFIGURED" if enabled else "DISABLED"
    result = dict.fromkeys(
        ("Rootless Runtime", "Deployment Agent", "Gateway Agent", "Module execution"), unavailable
    )
    if not enabled or not config["RUNTIME_SOCKET"]:
        return result
    result["Module execution"] = "NOT VERIFIED"
    path = Path(config["RUNTIME_SOCKET"])
    docker = ["docker", "--host", "unix://" + str(path)]
    try:
        metadata = path.lstat()
        if (
            sys.platform != "linux"
            or not stat.S_ISSOCK(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or path.resolve(strict=True) != path
            or path in (Path("/run/docker.sock"), Path("/var/run/docker.sock"))
        ):
            raise ConfigurationError("Runtime socket denied")
        info = json.loads(command([*docker, "info", "--format", "{{json .}}"], root=root, timeout=15))
        stack = command(["docker", "info", "--format", "{{.ID}}"], root=root, timeout=15).decode().strip()
        options = info.get("SecurityOptions", [])
        if (
            info.get("ID") != config["RUNTIME_ENGINE_ID"]
            or info["ID"] == stack
            or info.get("OSType") != "linux"
            or str(info.get("CgroupVersion")) != "2"
            or "name=rootless" not in options
            or not any(option.startswith("name=seccomp") for option in options)
            or not all(
                info.get(key) is True for key in ("MemoryLimit", "SwapLimit", "PidsLimit", "CpuCfsQuota")
            )
        ):
            raise ConfigurationError("Runtime isolation unavailable")
        labels = (
            command(
                [*docker, "ps", "-a", "--format", '{{.Label "io.xarionix.deployment.host"}}'],
                root=root,
                timeout=15,
            )
            .decode()
            .splitlines()
        )
        if any(label != config["RUNTIME_HOST_ID"] for label in labels):
            raise ConfigurationError("Runtime daemon is not dedicated to the configured host")
    except (OSError, ValueError, KeyError, ConfigurationError):
        result["Rootless Runtime"] = "FAILED"
        return result
    result["Rootless Runtime"] = "READY"
    if config["STORAGE_BACKEND"] == "postgresql":
        reference = config["RUNTIME_POSTGRES_IMAGE"]
        if not reference:
            result["Module PostgreSQL policy image"] = "NOT CONFIGURED"
            return result
        try:
            raw = command(
                [*docker, "image", "inspect", "--format", "{{json .}}", reference], root=root, timeout=15
            )
            image = json.loads(raw)
            expected = reference.rpartition("@")[2]
            pinned = (
                any(item.rpartition("@")[2] == expected for item in image.get("RepoDigests") or [])
                if "@" in reference
                else image.get("Id") == reference
            )
            config_image = image["Config"]
            ready = (
                pinned
                and config_image.get("User") == "70:70"
                and (config_image.get("Labels") or {}).get("io.xarionix.postgres.policy") == "unix-socket-v1"
            )
        except (ValueError, KeyError, ConfigurationError):
            ready = False
        result["Module PostgreSQL policy image"] = "READY" if ready else "FAILED"
    return result
