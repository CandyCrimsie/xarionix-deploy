"""Clone only reviewed immutable component refs. Credentials stay in inherited env."""

import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit


def main():
    base = os.environ["CI_SERVER_URL"].rstrip("/")
    if urlsplit(base).scheme != "https" and os.environ.get("XARIONIX_CI_TRUSTED_HTTP") != "true":
        raise RuntimeError(
            "CI component checkout requires HTTPS; use a trusted local mirror without embedding credentials"
        )
    namespace = os.environ["CI_PROJECT_NAMESPACE"]
    if not re.fullmatch(r"[A-Za-z0-9_/-]+", namespace):
        raise ValueError("Invalid GitLab namespace")
    helper = tempfile.NamedTemporaryFile(mode="w", prefix="xarionix-askpass-", delete=False)
    helper.write(
        '#!/bin/sh\ncase "$1" in\n*Username*) printf "%s\\n" gitlab-ci-token ;;\n*Password*) printf "%s\\n" "$CI_JOB_TOKEN" ;;\n*) exit 1 ;;\nesac\n'
    )
    helper.close()
    Path(helper.name).chmod(0o700)
    import atexit

    atexit.register(lambda: Path(helper.name).unlink(missing_ok=True))
    os.environ["GIT_ASKPASS"] = helper.name
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    parent = Path(__file__).resolve().parents[2]
    for component in ("core", "web", "erp"):
        reference = os.environ.get("XARIONIX_" + component.upper() + "_REF", "")
        if not re.fullmatch(r"[0-9a-f]{40}", reference):
            raise ValueError("Provide reviewed immutable XARIONIX_" + component.upper() + "_REF")
        target = parent / ("xarionix-" + component)
        if target.exists():
            raise ValueError("Refusing to replace an existing component checkout")
        target.mkdir(mode=0o700)
        for argv in (
            ["git", "init", "-q", str(target)],
            [
                "git",
                "-C",
                str(target),
                "remote",
                "add",
                "origin",
                base + "/" + namespace + "/xarionix-" + component + ".git",
            ],
            ["git", "-C", str(target), "fetch", "--depth=1", "origin", reference],
            ["git", "-C", str(target), "checkout", "--detach", "FETCH_HEAD"],
        ):
            result = subprocess.run(argv, capture_output=True, check=False)
            if result.returncode:
                raise RuntimeError("Pinned component checkout failed; no credentials printed")
        head = subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD"], text=True).strip()
        if head != reference:
            raise ValueError("Component HEAD mismatch")
        print(component, head)


if __name__ == "__main__":
    main()
