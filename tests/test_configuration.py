import stat
import tempfile
import unittest
from pathlib import Path

from scripts.settings import (
    DEFAULTS,
    ConfigurationError,
    initialize,
    load,
    read_env,
    validate,
)
from scripts.topology import render


class ConfigurationTests(unittest.TestCase):
    def test_repeated_init_preserves_secrets_and_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(dict(DEFAULTS), root)
            before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            initialize(dict(DEFAULTS), root)
            self.assertEqual(
                before,
                {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()},
            )
            self.assertEqual(stat.S_IMODE((root / ".env").stat().st_mode), 0o600)
            self.assertEqual(load(root), DEFAULTS)
            with self.assertRaises(ConfigurationError):
                initialize(DEFAULTS | {"PROJECT": "xarionix-other"}, root)

    def test_no_shell_expansion_and_no_private_env_in_web(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "invalid.env").write_text("XARIONIX_PROJECT=$(touch injected)\n")
            with self.assertRaises(ConfigurationError):
                read_env(root / "invalid.env")
            initialize(dict(DEFAULTS), root)
            document = render(DEFAULTS, root)
            self.assertNotIn("env_file", document["services"]["web"])
            self.assertNotIn("erp", document["services"])
            self.assertNotIn("erp-postgres", document["services"])
            self.assertNotIn("module-postgres", document["services"])
            for name in ("core-db-app", "keycloak-admin", "erp-jwt"):
                self.assertNotIn(
                    (root / "secrets" / name).read_text(),
                    (root / "compose.yaml").read_text(),
                )
                self.assertNotIn(
                    (root / "secrets" / name).read_text(),
                    (root / "config/generated/console-config.json").read_text(),
                )

    def test_external_keycloak_has_no_local_identity_database(self):
        c = DEFAULTS | {
            "KEYCLOAK_MODE": "external",
            "OIDC_ISSUER": "https://identity.example.test/realms/company",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(c, root)
            document = render(c, root)
            self.assertNotIn("keycloak", document["services"])
            self.assertNotIn("keycloak-postgres", document["services"])
            self.assertNotIn(
                "XARIONIX_OIDC_BACKCHANNEL",
                (root / "config/generated/core.env").read_text(),
            )

    def test_project_ownership_and_secret_symlink_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(dict(DEFAULTS), root)
            with self.assertRaises(ConfigurationError):
                render(DEFAULTS | {"PROJECT": "xarionix-other"}, root)
            path = root / "secrets/core-db-app"
            path.unlink()
            path.symlink_to(root / "secrets/keycloak-admin")
            with self.assertRaises(ConfigurationError):
                render(DEFAULTS, root)

    def test_existing_erp_data_requires_explicit_upgrade_consent(self):
        with self.assertRaises(ConfigurationError):
            validate(DEFAULTS | {"ERP_ENABLED": "true", "ERP_DATABASE_HOST": "database.example.test"})


class ProductionConfigurationTests(unittest.TestCase):
    def test_production_has_no_source_builds_and_tls_is_readable_only_inside_private_edge_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.chmod(0o700)
            certificate, key = root / "provided.crt", root / "provided.key"
            certificate.write_text("test-only certificate material")
            key.write_text("test-only private key material")
            key.chmod(0o600)
            config = DEFAULTS | {
                "MODE": "production",
                "CORE_IMAGE": "example/core@sha256:" + "0" * 64,
                "WEB_IMAGE": "example/web@sha256:" + "1" * 64,
                "WEB_ORIGIN": "https://web.example.test",
                "KEYCLOAK_ORIGIN": "https://identity.example.test",
                "OIDC_ISSUER": "https://identity.example.test/realms/xarionix",
                "TLS_CERT": str(certificate),
                "TLS_KEY": str(key),
                "KEYCLOAK_TLS_CERT": str(certificate),
                "KEYCLOAK_TLS_KEY": str(key),
            }
            initialize(config, root)
            document = render(config, root)
            self.assertTrue(all("build" not in service for service in document["services"].values()))
            self.assertEqual(document["services"]["web"]["user"], "101:101")
            self.assertEqual(stat.S_IMODE((root / "config/generated").stat().st_mode), 0o700)
            self.assertEqual((root / "config/generated/web.key").read_bytes(), key.read_bytes())
            self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)


class ServiceCredentialTests(unittest.TestCase):
    def test_external_erp_requires_its_existing_secret_before_init_writes_configuration(self):
        c = DEFAULTS | {
            "ERP_ENABLED": "true",
            "ERP_DATABASE_HOST": "postgres.example.test",
            "ERP_DATABASE_NAME": "erp",
            "ERP_DATABASE_USER": "erp_app",
            "ERP_EXISTING_DATA_APPROVED": "true",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ConfigurationError, "erp-db"):
                initialize(c, root)
            self.assertFalse((root / ".env").exists())
            value = " ssh-test@literal-$variable:one "
            initialize(c, root, supplied={"erp-db": value})
            document = render(c, root)
            self.assertNotIn("erp-postgres", document["services"])
            self.assertEqual((root / "secrets/erp-db").read_text(), value)
            environment = (root / "config/generated/erp.env").read_text()
            self.assertIn("%24variable%3Aone%20", environment)
            self.assertNotIn(value, (root / "compose.yaml").read_text())

    def test_map_requires_explicit_provider_key_and_internal_proxy(self):
        c = DEFAULTS | {"ERP_ENABLED": "true", "MAP_ENABLED": "true", "MAP_KEY_CONFIGURED": "true"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ConfigurationError, "map-provider-key"):
                initialize(c, root)
            initialize(c, root, supplied={"map-provider-key": "disposable-key"})
            proxy = render(c, root)["services"]["map-proxy"]
            self.assertNotIn("ports", proxy)
            self.assertEqual(proxy["environment"]["MAP_TILES_RPS"], "28")
            self.assertIn("http://127.0.0.1:8080/healthz", proxy["healthcheck"]["test"])


if __name__ == "__main__":
    unittest.main()


def test_isolated_site_opt_in():
    from scripts.topology import nginx

    config = DEFAULTS | {"CUSTOM_ASSET_ORIGIN": "http://localhost:9040", "CUSTOM_MODULES": "example-demo"}
    validate(config)
    result = nginx(config)
    assert "listen 8081" in result and "proxy_pass_request_headers off" in result
    assert "http://localhost:9040;" in result
    assert "listen 8081" not in nginx(DEFAULTS)
    for site in [result, nginx(DEFAULTS)]:
        assert "location /assets/ { try_files $uri =404; }" in site
    with unittest.TestCase().assertRaises(ConfigurationError):
        validate(config | {"CUSTOM_ASSET_ORIGIN": config["WEB_ORIGIN"]})


def test_coordination_has_private_network_and_stable_acls(tmp_path):
    c = DEFAULTS | {"CORE_WORKERS": "2"}
    initialize(c, tmp_path)
    document = render(c, tmp_path)
    service = document["services"]["coordination"]
    assert service["networks"] == ["coordination"]
    assert document["networks"]["coordination"] == {"internal": True}
    assert "ports" not in service and service["read_only"]
    assert all(mount["type"] == "bind" and mount["read_only"] for mount in service["volumes"])
    assert "coordination" not in document["services"]["web"]["networks"]
    assert "coordination" not in document["services"]["migrate"]["networks"]
    config = tmp_path / "config/generated/valkey.conf"
    before = config.read_bytes()
    assert b'save ""' in before and b"appendonly no" in before
    for name in ("coordination-core", "coordination-health"):
        secret = (tmp_path / "secrets" / name).read_bytes()
        assert secret not in before and secret not in (tmp_path / "compose.yaml").read_bytes()
    assert render(c, tmp_path) == document
    assert config.read_bytes() == before
