"""The container image (RUN-8). The acceptance tests cover what FlowBridge does inside it."""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.conftest import StartService
from tests.support import containers
from tests.support import stand_in as answers
from tests.support.service import settings, wait_until
from tests.support.stand_in import StandIn

EVENT = {"type": "task.one"}


def test_run_8_it_runs_as_a_non_root_user_with_a_numeric_uid(
    image: str, stand_in: StandIn, start_service: StartService
) -> None:
    user: str = containers.inspect(image)["Config"]["User"]
    uid, gid = user.split(":")
    assert int(uid) > 0
    assert int(gid) > 0
    service = start_service(settings({"task.one": stand_in.url()}))
    status = Path(f"/proc/{service.main_pid()}/status").read_text()
    ids = re.findall(r"^[UG]id:\t(.+)$", status, re.MULTILINE)
    assert ids == ["\t".join([uid] * 4), "\t".join([gid] * 4)]


def test_run_8_the_configuration_comes_with_a_mount(image: str) -> None:
    """The image brings none of its own and says where it looked."""
    result = subprocess.run(
        ["docker", "run", "--rm", *containers.HARDENING, image],
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1
    (line,) = result.stdout.splitlines()
    entry = json.loads(line)
    assert entry["event"] == "config_error"
    assert entry["message"].startswith("/etc/flowbridge/config.yaml ")
    assert entry["message"].endswith("No such file or directory")


def test_run_8_signals_reach_the_server(
    image: str, stand_in: StandIn, start_service: StartService
) -> None:
    entry_point = containers.inspect(image)["Config"]["Entrypoint"]
    assert entry_point == ["flowbridge", "--config", "/etc/flowbridge/config.yaml"]
    service = start_service(settings({"task.one": stand_in.url()}))
    stand_in.answers["/"] = answers.after(1)
    with ThreadPoolExecutor() as pool:
        post = pool.submit(service.post, EVENT)
        wait_until(lambda: stand_in.requests)
        assert service.stop(within=5) == 0
        assert post.result().status == 200


def test_run_8_it_needs_no_writable_file_system(
    image: str, stand_in: StandIn, start_service: StartService
) -> None:
    service = start_service(settings({"task.one": stand_in.url()}))
    limits = containers.inspect(service.container)["HostConfig"]
    assert limits["ReadonlyRootfs"] is True
    assert not limits.get("Tmpfs")
    assert service.post(EVENT).status == 200
    assert service.error_text() == ""
