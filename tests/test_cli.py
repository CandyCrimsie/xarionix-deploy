import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.cli import backup, command, main, restore
from scripts.settings import DEFAULTS, ConfigurationError, initialize
from scripts.topology import render


class CLITests(unittest.TestCase):
    def test_errors_never_echo_expanded_secret_bearing_output(self):
        result = subprocess.CompletedProcess([], 1, b"secret-password", b"invalid secret-token")
        with patch("scripts.cli.subprocess.run", return_value=result):
            with self.assertRaises(ConfigurationError) as error:
                command(["docker", "info"])
        self.assertNotIn("secret", str(error.exception))

    def test_missing_engine_fails_without_shell_or_trace(self):
        with patch("scripts.cli.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaises(ConfigurationError):
                command(["docker", "info"])

    def test_backup_failure_always_resumes_previously_running_writers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(DEFAULTS.copy(), root)
            render(DEFAULTS, root)
            calls = []

            def compose(c, args, **kwargs):
                calls.append(args)
                if "pg_dump" in args:
                    raise ConfigurationError("dump failed")
                return b""

            with (
                patch(
                    "scripts.cli.status",
                    return_value=[{"Service": "core", "State": "running"}],
                ),
                patch("scripts.cli.compose", side_effect=compose),
                patch("scripts.cli.verify_ownership"),
            ):
                with self.assertRaises(ConfigurationError):
                    backup(DEFAULTS, root=root)
            self.assertEqual(calls[0], ["stop", "core"])
            self.assertEqual(calls[-1], ["start", "core"])

    def test_backup_command_resumes_but_upgrade_keeps_writers_stopped_until_migration(
        self,
    ):
        for action, expected in (("backup", {}), ("upgrade", {"resume": False})):
            with (
                patch("sys.argv", ["xarionix", action, "--yes"]),
                patch("scripts.cli.load", return_value=DEFAULTS),
                patch("scripts.cli.backup") as call,
                patch("scripts.cli.up"),
            ):
                main()
            call.assert_called_once_with(DEFAULTS, **expected)

    def test_restore_rejects_corrupted_dump_before_changing_any_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o700)
            (root / "postgres.dump").write_bytes(b"modified")
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "project": "different",
                        "files": {"postgres.dump": "0" * 64},
                    }
                )
            )
            (root / "manifest.json").chmod(0o600)
            with patch("scripts.cli.compose") as compose:
                with self.assertRaises(ConfigurationError):
                    restore(DEFAULTS, root)
                compose.assert_not_called()


class RuntimePreflightTests(unittest.TestCase):
    def test_unavailable_runtime_is_separate_from_platform_readiness(self):
        from scripts.runtime import checks

        with patch("scripts.runtime.Path.lstat", side_effect=FileNotFoundError):
            config = DEFAULTS | {
                "MODULE_RUNTIME_ENABLED": "true",
                "RUNTIME_SOCKET": "/run/user/1000/docker.sock",
            }
            result = checks(config, Path.cwd(), None)
        self.assertEqual(result["Rootless Runtime"], "FAILED")
        self.assertEqual(result["Module execution"], "NOT VERIFIED")

    def test_owner_guard_rejects_foreign_compose_project_before_down(self):
        from scripts.cli import verify_ownership

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(DEFAULTS.copy(), root)
            render(DEFAULTS, root)
            with (
                patch(
                    "scripts.cli.command",
                    side_effect=[b"container-id\n", b'{"io.xarionix.workspace":"other"}'],
                ),
                self.assertRaisesRegex(ConfigurationError, "workspace identity"),
            ):
                verify_ownership(DEFAULTS, root=root)
