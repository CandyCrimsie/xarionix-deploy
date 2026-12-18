"""Required real installation, browser, restart and disaster-recovery rehearsal."""

import os
import shutil
import socket
import subprocess

from .cli import backup, command, compose, doctor, restore, up, verify_ownership
from .settings import DEFAULTS, ROOT, initialize
from .topology import render


def port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def main():
    job = os.environ.get("CI_JOB_ID", "")
    if not job.isdigit() or (ROOT / ".env").exists():
        raise RuntimeError("Fresh disposable CI checkout and CI_JOB_ID required")
    c = DEFAULTS | {
        "PROJECT": "xarionix-e2e-" + job,
        "WEB_ORIGIN": f"http://localhost:{port()}",
        "KEYCLOAK_ORIGIN": f"http://localhost:{port()}",
        "ERP_ENABLED": "true",
    }
    c["OIDC_ISSUER"] = c["KEYCLOAK_ORIGIN"] + "/realms/xarionix"
    destination = ROOT.parent / ("xarionix-restore-" + job)
    if destination.exists():
        raise RuntimeError("Refusing existing restore workspace")
    try:
        initialize(c)
        render(c, ROOT)
        up(c)
        command(
            [
                str(ROOT.parent / "xarionix-core/.venv/bin/python"),
                "tests/installation_e2e.py",
                "--disposable",
            ],
            timeout=1200,
        )
        source = backup(c)
        state = (ROOT / "state/browser-e2e.json").read_bytes()
        compose(c, ["down"])
        shutil.copytree(
            ROOT,
            destination,
            ignore=shutil.ignore_patterns(
                ".git",
                ".env",
                "secrets",
                "state",
                "backups",
                "generated",
                "__pycache__",
                "compose.yaml",
            ),
        )
        new = c | {"PROJECT": c["PROJECT"] + "-restore"}
        initialize(new, destination)
        render(new, destination)
        restore(new, source, root=destination)
        up(new, root=destination)
        result = subprocess.run(
            ["node", "tests/browser.mjs"],
            cwd=destination,
            input=state,
            check=False,
            timeout=240,
        )
        if result.returncode or doctor(new, root=destination)["Platform"] != "READY":
            raise RuntimeError("Restored browser/identity validation failed")
        print("Installation, PKCE/MFA/RBAC, restart and restore validation passed")
    finally:
        # Only two projects created by this explicit CI job. No global prune.
        for root, config in (
            (destination, c | {"PROJECT": c["PROJECT"] + "-restore"}),
            (ROOT, c),
        ):
            if (root / "compose.yaml").is_file() and config["PROJECT"].startswith("xarionix-e2e-" + job):
                verify_ownership(config, root=root)
                compose(config, ["down", "--volumes", "--remove-orphans"], root=root)


if __name__ == "__main__":
    main()
