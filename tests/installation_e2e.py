"""Explicit E2E against this disposable workspace. Never imports business application code."""

import argparse
import base64
import json
import secrets
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.cli import compose, doctor
from scripts.settings import ROOT, load


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--disposable", action="store_true", required=True)
    args = parser.parse_args()
    c = load()
    if (
        not args.disposable
        or not c["PROJECT"].startswith("xarionix-e2e-")
        or c["MODE"] != "development"
        or c["KEYCLOAK_MODE"] != "managed"
    ):
        raise ValueError("Explicit managed disposable development stack required")
    import httpx

    users = {}
    prefix = "e2e-" + uuid4().hex[:10]
    with httpx.Client(trust_env=False, timeout=15) as client:
        token = client.post(
            c["KEYCLOAK_ORIGIN"] + "/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": "bootstrap-admin",
                "password": (ROOT / "secrets/keycloak-admin").read_text().strip(),
            },
        )
        token.raise_for_status()
        headers = {"Authorization": "Bearer " + token.json()["access_token"]}
        for role in ("admin", "member"):
            name = prefix + "-" + role
            subject, identity, user = str(uuid4()), str(uuid4()), str(uuid4())
            password = secrets.token_urlsafe(32)
            otp = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
            response = client.post(
                c["KEYCLOAK_ORIGIN"] + "/admin/realms/xarionix/users",
                headers=headers,
                json={
                    "id": subject,
                    "username": name,
                    "enabled": True,
                    "emailVerified": True,
                    "firstName": role,
                    "lastName": "Test",
                    "email": name + "@example.invalid",
                    "requiredActions": [],
                    "credentials": [{"type": "password", "value": password, "temporary": False}],
                },
            )
            response.raise_for_status()
            # Admin API assigns the external identity. Seed Core only after checking it.
            subject = str(UUID(response.headers["location"].rstrip("/").split("/")[-1]))
            uri = c["KEYCLOAK_ORIGIN"] + "/admin/realms/xarionix/users/" + subject
            client.put(
                uri,
                headers=headers,
                json={
                    "requiredActions": [],
                    "credentials": [
                        {
                            "type": "otp",
                            "secretData": json.dumps({"value": otp}),
                            "credentialData": json.dumps(
                                {
                                    "digits": 6,
                                    "counter": 0,
                                    "period": 30,
                                    "algorithm": "HmacSHA1",
                                    "subType": "totp",
                                }
                            ),
                        }
                    ],
                },
            ).raise_for_status()
            # Trusted operator seed in an explicitly disposable DB. No first-login admin bypass.
            statement = f"INSERT INTO users(id,display_name) VALUES ('{user}','E2E'); INSERT INTO identities(id,issuer,subject,user_id,principal_type) VALUES ('{identity}','{c['OIDC_ISSUER']}','{subject}','{user}','human');"
            compose(
                c,
                [
                    "exec",
                    "-T",
                    "postgres",
                    "psql",
                    "-U",
                    "core_bootstrap",
                    "-d",
                    "xarionix_core",
                    "-v",
                    "ON_ERROR_STOP=1",
                ],
                data=statement.encode(),
            )
            if role == "admin":
                # Rehearsal workspace is single-use. A second run creates an ordinary
                # user and grants via the existing trusted operator tool if bootstrapped.
                existing = compose(
                    c,
                    [
                        "exec",
                        "-T",
                        "postgres",
                        "psql",
                        "-U",
                        "core_bootstrap",
                        "-d",
                        "xarionix_core",
                        "-Atc",
                        "SELECT count(*) FROM platform_admins",
                    ],
                )
                if existing.strip() != b"0":
                    raise ValueError("Use a clean disposable workspace for initial-admin E2E")
                compose(
                    c,
                    [
                        "exec",
                        "-T",
                        "core",
                        "python",
                        "-m",
                        "scripts.platform_admin",
                        "bootstrap",
                        "--identity-id",
                        identity,
                    ],
                )
            users[name] = {"password": password, "otp": otp}
    state = json.dumps(
        {
            "origin": c["WEB_ORIGIN"],
            "issuer": c["OIDC_ISSUER"],
            "users": users,
            "admin": prefix + "-admin",
        }
    ).encode()
    from scripts.settings import write

    write(ROOT / "state/browser-e2e.json", state)
    subprocess.run(["node", "tests/browser.mjs"], cwd=ROOT, input=state, check=True, timeout=240)
    if doctor(c)["Platform"] != "READY":
        raise ValueError("Deployment doctor failed")
    before = {path.name: path.read_bytes() for path in (ROOT / "secrets").iterdir()}
    compose(c, ["down"])
    compose(c, ["up", "-d", "--wait", "--wait-timeout", "600"], timeout=900)
    assert before == {path.name: path.read_bytes() for path in (ROOT / "secrets").iterdir()}
    assert doctor(c)["Platform"] == "READY"
    print("Deployment restart preserved credentials and persistent databases")


if __name__ == "__main__":
    main()
