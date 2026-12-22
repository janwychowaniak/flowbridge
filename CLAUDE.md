# FlowBridge

A lightweight HTTP proxy for JSON webhooks: it filters events, picks a destination by a field of
the event and relays the response. `docs/spec.md` is the only statement of its behaviour. When the
code and the specification disagree, one of them has a defect; the specification changes only by
the owner's decision.

## Commands

```sh
git config core.hooksPath .githooks    # once per clone: the secret scan before commits and pushes
uv sync                                # the environment, from uv.lock

uv run flowbridge --config config.yaml # a config*.yaml in the root is ignored by git
uv run pytest                          # tests/unit and tests/tools are quick, tests/acceptance is not
uv run ruff check . && uv run ruff format . && uv run mypy

uv run pytest --junitxml=report.xml && uv run python -m tools.check_requirements report.xml
uv run python -m tools.check_mutations # deliberate defects, all of which the tests have to notice
```

CI runs all of it on every push and pull request.

## Conventions

- **Requirements.** Every requirement in the specification has an identifier, such as `FLT-3`, and
  at least one test whose name starts with it: `test_flt_3_an_empty_rule_list_...`. Requirements
  that wait for their tests are listed in `tests/deferred_requirements.txt`.
- **Tests.** Unit tests cover the semantics. Acceptance tests run the `flowbridge` command as a
  process and look at it from outside, with a stand-in destination on raw sockets
  (`tests/support/stand_in.py`). A new core behaviour gets a deliberate defect in
  `tools/check_mutations.py`.
- **Neutral content.** The repository is generic. Examples, tests, comments and commit messages use
  invented names (`task.completed`, `worker-a.example.net`, `203.0.113.9`), never names, event
  shapes or vocabulary of a real deployment.
- **Nothing secret in the log.** Event bodies, header fields and destination URLs are never logged
  (LOG-5). Library exceptions quote them, so log an error's class, not its text.
- **Language.** Everything in the repository is in English.

## Structure

`cli` reads the configuration (`config`, on top of `strictyaml`) and hands it to `server`, which
runs gunicorn from code: one worker process with threads, in a subclass of gunicorn's own worker
(`worker`). `app` holds the endpoints and the way of an event: `events` parses it, `filtering` and
`routing` decide (pure functions), `headers` and `forwarding` carry it out. `stats` and `logs` are
used by all.

The reasons for what looks roundabout stand in the docstrings: why every forward has a thread and a
connection of its own and why requests' `Session` is not used (`forwarding`), why gunicorn's worker
is subclassed (`worker`), and what gunicorn would otherwise log or take from the environment
(`server`).
