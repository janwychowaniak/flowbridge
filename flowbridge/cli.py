"""The `flowbridge` command (section 1 of the spec)."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from flowbridge import config, logs, server
from flowbridge.strictyaml import render_path


def main(arguments: Sequence[str] | None = None) -> None:
    """Validates the configuration and then serves; the process ends with it."""
    options = _parse(arguments)
    logs.set_up("info")
    try:
        settings = config.load(options.config)
    except config.InvalidConfig as error:
        _log_problems(options.config, error)
        sys.exit(1)
    logs.set_up(settings.server.log_level)
    if options.validate_only:
        logs.log("info", "config_valid", f"{options.config} is a valid configuration")
        return
    server.serve(settings)


def _parse(arguments: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="flowbridge",
        description="Filters JSON webhooks and forwards each one to the destination it calls for.",
        allow_abbrev=False,
        add_help=False,
    )
    parser.add_argument("--help", action="help", help="show this message and exit")
    parser.add_argument(
        "--config", metavar="PATH", type=Path, required=True, help="the configuration file (YAML)"
    )
    parser.add_argument(
        "--validate-only", action="store_true", help="check the configuration file and exit"
    )
    return parser.parse_args(arguments)


def _log_problems(path: Path, error: config.InvalidConfig) -> None:
    """Writes one entry that names every problem and where it is (RUN-5)."""
    problems = []
    for problem in error.problems:
        entry: dict[str, object] = {"problem": problem.message}
        if problem.path:
            entry["path"] = render_path(problem.path)
        if problem.line is not None:
            entry |= {"line": problem.line, "column": problem.column}
        problems.append(entry)
    first = error.problems[0]
    where = f"{render_path(first.path)}: " if first.path else ""
    logs.log(
        "error",
        "config_error",
        f"{path} is not a valid configuration: {where}{first.message}",
        category="CONFIG_ERROR",
        problems=problems,
    )
