"""Offline Compose matrix using disposable configuration and secrets."""

import subprocess
import tempfile
from itertools import product
from pathlib import Path

from scripts.settings import DEFAULTS, initialize, write
from scripts.topology import render


def verify(mode, keycloak, erp):
    with tempfile.TemporaryDirectory(prefix="xarionix-validate-") as folder:
        root = Path(folder)
        config = DEFAULTS | {
            "PROJECT": "xarionix-ci-validation",
            "MODE": mode,
            "ERP_ENABLED": str(erp).lower(),
            "KEYCLOAK_MODE": keycloak,
        }
        if mode != "development":
            certificate, key = root / "example.crt", root / "example.key"
            # Compose validates topology and mounted paths here. nginx -t with
            # real temporary certificates is a separate TLS smoke test.
            write(certificate, "test-only certificate path\n")
            write(key, "test-only key path\n")
            config |= {
                "WEB_ORIGIN": "https://web.example.invalid",
                "KEYCLOAK_ORIGIN": "https://identity.example.invalid",
                "OIDC_ISSUER": "https://identity.example.invalid/realms/xarionix",
                "CORE_IMAGE": "example/core@sha256:" + "0" * 64,
                "WEB_IMAGE": "example/web@sha256:" + "1" * 64,
                "ERP_IMAGE": "example/erp@sha256:" + "2" * 64,
                "TLS_CERT": str(certificate),
                "TLS_KEY": str(key),
                "KEYCLOAK_TLS_CERT": str(certificate),
                "KEYCLOAK_TLS_KEY": str(key),
            }
        if keycloak == "external":
            config["OIDC_ISSUER"] = "https://identity.example.invalid/realms/company"
        initialize(config, root)
        render(config, root)
        result = subprocess.run(
            ["docker", "compose", "-f", str(root / "compose.yaml"), "config", "-q"],
            capture_output=True,
            check=False,
            timeout=30,
        )
        if result.returncode:
            raise RuntimeError(f"Compose matrix validation failed for {mode}, {keycloak}, ERP {erp}")
        print("Compose valid", mode, keycloak, "ERP", erp)


def main():
    for case in product(("development", "staging", "production"), ("managed", "external"), (False, True)):
        verify(*case)


if __name__ == "__main__":
    main()
