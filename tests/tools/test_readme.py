"""The README and the Compose example: what they state, and the tool that runs the quick start."""

import re
import subprocess
from pathlib import Path

import yaml

from flowbridge import __version__, config
from tools.quick_start import ROOT, Step, matches, script, steps

README = """\
# Title

```sh
not this one
```

## Quick start

```sh
cd examples
one
```

Words.

```sh
two
```

```json
{"id": "…"}
```

## Configuration

```sh
nor this one
```
"""


def test_the_steps_are_the_blocks_of_the_quick_start() -> None:
    assert steps(README) == [Step("cd examples\none\n"), Step("two\n", '{"id": "…"}\n')]


def test_the_ellipsis_stands_for_any_text() -> None:
    shown = '{\n  "id": "…",\n  …\n  "last": 1.5\n}\n'
    assert matches(shown, '{\n  "id": "a\nb",\n  "c": 1,\n  "last": 1.5\n}')
    assert not matches(shown, '{\n  "id": "a",\n  "c": 1,\n  "last": 1x5\n}')
    assert not matches(shown, '{\n  "id": "a",\n  "c": 1,\n  "last": 1.5\n} and more')


def run(folder: Path, *commands: str) -> int:
    chosen = [Step(f"{command}\n") for command in commands]
    return subprocess.run(["bash", "-c", script(chosen, str(folder))], check=False).returncode


def test_the_steps_share_a_shell_and_each_has_its_own_output(tmp_path: Path) -> None:
    assert run(tmp_path, "cd /", "pwd", "echo end") == 0
    assert [(tmp_path / name).read_text() for name in "012"] == ["", "/\n", "end\n"]


def test_a_failing_step_ends_the_quick_start_and_the_last_one_still_runs(tmp_path: Path) -> None:
    assert run(tmp_path, "false", "echo two", "echo end") == 1
    assert not (tmp_path / "1").exists()
    assert (tmp_path / "2").read_text() == "end\n"


def test_the_configuration_in_the_readme_is_valid(tmp_path: Path) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    (example,) = re.findall(r"^```yaml\n(.*?)^```$", readme, re.MULTILINE | re.DOTALL)
    path = tmp_path / "config.yaml"
    path.write_text(example, encoding="utf-8")
    assert config.load(path).general.route_timeout == 5


def test_the_compose_example_runs_the_image_of_this_version() -> None:
    example = yaml.safe_load((ROOT / "examples" / "compose.yaml").read_text(encoding="utf-8"))
    images = {service["image"] for service in example["services"].values()}
    assert images == {f"ghcr.io/janwychowaniak/flowbridge:{__version__}"}
