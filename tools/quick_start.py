"""Runs the README's quick start and compares what it prints with what the README shows.

    python -m tools.quick_start

It needs Docker. Every `sh` block of the section "Quick start" is a step, and all of them run in
one shell, from the root of the repository. The block after a step, if it is in another language,
shows the output, where `…` stands for any text. The last step cleans up, so it always runs.
"""

import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parents[1]


@dataclass(frozen=True)
class Step:
    commands: str
    output: str | None = None


def main() -> int:
    chosen = steps((ROOT / "README.md").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as folder:
        shell = subprocess.run(["bash", "-c", script(chosen, folder)], cwd=ROOT, check=False)
        if shell.returncode != 0:
            print(f"the quick start failed with exit code {shell.returncode}")
            return 1
        printed = [Path(folder, str(n)).read_text(encoding="utf-8") for n in range(len(chosen))]
    wrong = 0
    for step, output in zip(chosen, printed, strict=True):
        if step.output is not None and not matches(step.output, output):
            print(f"{step.commands}printed\n{output}\nand the README shows\n{step.output}")
            wrong += 1
    print(f"{len(chosen)} steps ran, {wrong} printed something else than the README shows")
    return 1 if wrong else 0


def steps(readme: str) -> list[Step]:
    section = readme.partition("\n## Quick start\n")[2].partition("\n## ")[0]
    result: list[Step] = []
    for language, text in re.findall(r"^```(\w+)\n(.*?)^```$", section, re.MULTILINE | re.DOTALL):
        if language == "sh":
            result.append(Step(text))
        else:
            result[-1] = Step(result[-1].commands, text)
    return result


def script(chosen: list[Step], folder: str) -> str:
    """All steps for one shell; the output of each goes to a file named after its number."""
    parts = [f"{{\n{step.commands}}} > '{folder}/{number}'" for number, step in enumerate(chosen)]
    *others, last = parts
    return "\n".join(["set -euo pipefail", f"last() {last}", "trap last EXIT", *others])


def matches(shown: str, printed: str) -> bool:
    pattern = ".*?".join(re.escape(part) for part in shown.strip().split("…"))
    return re.fullmatch(pattern, printed.strip(), re.DOTALL) is not None


if __name__ == "__main__":
    sys.exit(main())
