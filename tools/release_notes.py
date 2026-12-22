"""Prints the message for a version's tag, from the version's entry in CHANGELOG.md.

    python -m tools.release_notes 0.1.1 > notes.txt
    git tag --annotate --cleanup=verbatim --file=notes.txt v0.1.1

The notes of an entry are what follows its last paragraph with a digest, up to its errata. The
release refuses a tag that says anything else, and puts the same text on GitHub.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("usage: python -m tools.release_notes X.Y.Z", file=sys.stderr)
        return 2
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    try:
        print(message(changelog, arguments[0]))
    except LookupError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def message(changelog: str, version: str) -> str:
    return f"FlowBridge {version}\n\n{notes(changelog, version)}"


def notes(changelog: str, version: str) -> str:
    entries = re.split(r"^## ", changelog, flags=re.MULTILINE)[1:]
    found = [entry for entry in entries if entry.split()[0] == version]
    if len(found) != 1:
        raise LookupError(f"CHANGELOG.md has {len(found)} entries for {version}")
    paragraphs = found[0].strip().split("\n\n")[1:]
    while any("sha256:" in paragraph for paragraph in paragraphs):
        paragraphs.pop(0)
    kept = []
    for paragraph in paragraphs:
        if paragraph.startswith("Erratum"):
            break
        kept.append(paragraph)
    if not kept:
        raise LookupError(f"CHANGELOG.md has no notes for {version}")
    return "\n\n".join(kept)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
