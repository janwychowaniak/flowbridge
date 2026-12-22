"""The changelog, and the tool that takes the message of a tag from it."""

import pytest

from flowbridge import __version__
from tools.release_notes import ROOT, main, message, notes

CHANGELOG = """\
# Changelog

Words about sha256: in general.

## 1.1.0 — unreleased

New things.

- One, over
  two lines.
- Two.

## 1.0.0 — 2026-01-01

`image@sha256:abc`

Configuration digest
`sha256:def`.

The first release.

- It works.

Erratum: it did not.

More about that.
"""


def test_the_notes_of_a_version_that_is_not_released_are_its_whole_entry() -> None:
    assert notes(CHANGELOG, "1.1.0") == "New things.\n\n- One, over\n  two lines.\n- Two."


def test_the_notes_leave_out_the_digests_and_the_errata() -> None:
    assert notes(CHANGELOG, "1.0.0") == "The first release.\n\n- It works."


def test_the_message_starts_with_the_name_and_the_version() -> None:
    assert message(CHANGELOG, "1.0.0").splitlines()[:3] == [
        "FlowBridge 1.0.0",
        "",
        "The first release.",
    ]


@pytest.mark.parametrize("version", ["1.0", "1.0.1", "2.0.0"])
def test_a_version_without_an_entry_is_an_error(version: str) -> None:
    with pytest.raises(LookupError, match="0 entries"):
        notes(CHANGELOG, version)


@pytest.mark.parametrize("entry", ["## 3.0.0 — unreleased\n", "## 3.0.0 — x\n\n`sha256:abc`\n"])
def test_an_entry_without_notes_is_an_error(entry: str) -> None:
    with pytest.raises(LookupError, match="no notes"):
        notes(entry, "3.0.0")


def test_the_changelog_has_notes_for_this_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([__version__]) == 0
    text = capsys.readouterr().out
    assert text.startswith(f"FlowBridge {__version__}\n\n")
    # Git would take a line that starts with # for a comment, and GitHub for a heading.
    assert not any(line.startswith("#") for line in text.splitlines())
    assert "sha256:" not in text


def test_every_version_has_one_entry() -> None:
    lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    versions = [line.split()[1] for line in lines if line.startswith("## ")]
    assert len(set(versions)) == len(versions)
    assert versions == sorted(versions, key=lambda v: [int(n) for n in v.split(".")], reverse=True)
