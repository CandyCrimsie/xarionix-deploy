"""Идемпотентная настройка только browser client управляемого Keycloak."""

import json
import urllib.parse
import urllib.request

from .settings import ConfigurationError
from .topology import realm


def provision(c, root):
    if c["KEYCLOAK_MODE"] != "managed":
        return
    base = c["KEYCLOAK_ORIGIN"]
    token = None

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    opener = urllib.request.build_opener(NoRedirect())

    def request(method, path, body=None, form=False):
        data = (
            urllib.parse.urlencode(body).encode()
            if form
            else json.dumps(body).encode()
            if body is not None
            else None
        )
        headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=15) as reply:
                raw = reply.read(262145)
                if len(raw) > 262144:
                    raise ConfigurationError("Keycloak response limit")
                return json.loads(raw) if raw else None
        except (OSError, ValueError):
            raise ConfigurationError(
                "Не удалось согласовать управляемый OIDC client; секреты не выведены"
            ) from None

    token = request(
        "POST",
        "/realms/master/protocol/openid-connect/token",
        {
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "bootstrap-admin",
            "password": (root / "secrets/keycloak-admin").read_text().strip(),
        },
        form=True,
    )["access_token"]
    prefix = "/admin/realms/xarionix/clients"
    matches = request("GET", prefix + "?clientId=" + urllib.parse.quote(c["CLIENT_ID"], safe=""))
    if (
        not isinstance(matches, list)
        or len(matches) != 1
        or matches[0].get("clientId") != c["CLIENT_ID"]
        or matches[0].get("publicClient") is not True
    ):
        raise ConfigurationError("Управляемый public browser client не найден или имеет несовместимый тип")
    current = matches[0]
    desired = realm(c)["clients"][1]
    uri = prefix + "/" + urllib.parse.quote(current["id"], safe="")
    for key in (
        "redirectUris",
        "webOrigins",
        "standardFlowEnabled",
        "implicitFlowEnabled",
        "directAccessGrantsEnabled",
        "serviceAccountsEnabled",
    ):
        current[key] = desired[key]
    current["attributes"] = current.get("attributes", {}) | desired["attributes"]
    request("PUT", uri, current)
    existing = request("GET", uri + "/protocol-mappers/models")
    for mapper in desired["protocolMappers"]:
        found = [m for m in existing if m.get("name") == mapper["name"]]
        if len(found) > 1 or (found and found[0].get("protocolMapper") != "oidc-audience-mapper"):
            raise ConfigurationError("Конфликт managed audience mapper")
        request(
            "PUT" if found else "POST",
            uri + "/protocol-mappers/models" + ("/" + found[0]["id"] if found else ""),
            mapper | ({"id": found[0]["id"]} if found else {}),
        )
