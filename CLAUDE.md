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
uv run python -m tools.check_mutations # deliberate defects, all of which the tests have to notice

docker build -t flowbridge:dev .       # the image; the next lines test it, and need Docker
export FLOWBRIDGE_IMAGE=flowbridge:dev FLOWBRIDGE_LOAD_SECONDS=30
uv run pytest --junitxml=report.xml && uv run python -m tools.check_requirements report.xml

uv run python -m tools.quick_start     # the README's, on the published image that examples/ names
```

CI runs all of it on every push and pull request, the quick start on the image that it has built.

## Conventions

- **Requirements.** Every requirement in the specification has an identifier, such as `FLT-3`, and
  at least one test whose name starts with it: `test_flt_3_an_empty_rule_list_...`. Requirements
  that wait for their tests are listed in `tests/deferred_requirements.txt`.
- **Tests.** Unit tests cover the semantics. Acceptance tests run the `flowbridge` command as a
  process and look at it from outside, with a stand-in destination on raw sockets
  (`tests/support/stand_in.py`). A new core behaviour gets a deliberate defect in
  `tools/check_mutations.py`.
- **Tests of the image.** With `FLOWBRIDGE_IMAGE` the acceptance tests run that image instead of
  the command. Only then do `tests/container` (the image and the Compose example) and `tests/load`
  (the performance) run, so only then is every requirement covered. A load takes the five minutes
  of PERF-1 unless `FLOWBRIDGE_LOAD_SECONDS` says otherwise.
- **Neutral content.** The repository is generic. Examples, tests, comments and commit messages use
  invented names (`task.completed`, `worker-a.example.net`, `203.0.113.9`), never names, event
  shapes or vocabulary of a real deployment.
- **Nothing secret in the log.** Event bodies, header fields and destination URLs are never logged
  (LOG-5). Library exceptions quote them, so log an error's class, not its text.
- **Language.** Everything in the repository is in English.

## Releases

1. On `main`, `pyproject.toml`, `uv.lock` (`uv lock`) and `examples/compose.yaml` get the new
   version, and `CHANGELOG.md` gets an entry with its notes. The notes have no headings. The
   README's example of loading an archive stays at 0.1.1.
2. The tag takes its message from that entry, once CI is green:

   ```sh
   uv run python -m tools.release_notes X.Y.Z > notes.txt
   git tag --annotate --cleanup=verbatim --file=notes.txt vX.Y.Z && git push origin vX.Y.Z
   ```

3. `.github/workflows/release.yml` runs the whole CI and all tests on the image, with the loads in
   full. Then it pushes that image to GHCR, makes the release on GitHub with the notes and the
   image as an archive, and runs the README's quick start on a clean machine. A job that fails after
   the push is re-run alone.
4. The date and the digests from the run's summary go into the entry.

A tag is never pushed again, not even to correct its message, because the version could then come
out under another digest. A correction goes into the changelog, as an erratum after the notes. The
exception is a tag whose run ended before the image was pushed: nothing came out under it, so it may
be deleted and made again.

## Structure

`cli` reads the configuration (`config`, on top of `strictyaml`) and hands it to `server`, which
runs gunicorn from code: one worker process with threads, in a subclass of gunicorn's own worker
(`worker`). `app` holds the endpoints and the way of an event: `events` parses it, `filtering` and
`routing` decide (pure functions), `headers` and `forwarding` carry it out. `app` counts in `stats`,
and `app`, `cli` and `server` write through `logs`.

The `Dockerfile` builds the image. `examples/` holds the deployment that section 12 of the
specification describes, with a small worker in the place of a destination.

The reasons for what looks roundabout stand in the docstrings and comments: why every forward has a
thread and a connection of its own and why requests' `Session` is not used (`forwarding`), why
gunicorn's worker is subclassed (`worker`), and what gunicorn would otherwise log or take from the
environment (`server`).
