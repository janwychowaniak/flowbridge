"""Docker, for the tests that need the image.

FLOWBRIDGE_IMAGE names the image to test. With it, the acceptance tests run that image instead of
the installed command, and the tests of the image and of its deployment run as well.
"""

import json
import os
import subprocess
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

IMAGE = os.environ.get("FLOWBRIDGE_IMAGE", "")
CONFIG = "/etc/flowbridge/config.yaml"
# The way FlowBridge is meant to run (DEP-6), so the tests run it this way too.
HARDENING = ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges")


def unique(role: str) -> str:
    """A name that no other container, network or run of the tests has."""
    return f"flowbridge-test-{role}-{uuid.uuid4().hex[:8]}"


def docker(*arguments: str | Path, environment: Mapping[str, str] | None = None) -> str:
    """Runs a docker command, which has to succeed, and returns what it wrote to stdout."""
    result = subprocess.run(
        ["docker", *arguments],
        capture_output=True,
        text=True,
        env={**os.environ, **(environment or {})},
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, (arguments, result.stdout, result.stderr)
    return result.stdout


def inspect(name: str) -> Any:
    """What Docker knows about a container or an image."""
    (found,) = json.loads(docker("inspect", name))
    return found


def remove(*containers: str) -> None:
    """Ends and removes containers; one that has already gone is no error."""
    command = ["docker", "rm", "--force", "--volumes", *containers]
    subprocess.run(command, capture_output=True, timeout=120, check=False)
