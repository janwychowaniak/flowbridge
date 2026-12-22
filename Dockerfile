# The FlowBridge image (RUN-8 of docs/spec.md). CI builds it with Docker's classic builder, so it
# keeps to what that builder knows: no RUN --mount, no heredoc and no COPY --link.

# Both images are pinned by digest, since tags move. Bump them deliberately, and uv together with
# its version in the workflows.
FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS base

FROM base AS build
COPY --from=uv /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# The dependencies first: their layer stays in the cache until the lock file changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY LICENSE README.md ./
COPY flowbridge ./flowbridge
RUN uv sync --locked --no-dev --no-editable

FROM base
LABEL org.opencontainers.image.source="https://github.com/janwychowaniak/flowbridge" \
      org.opencontainers.image.description="A lightweight, configuration-driven HTTP proxy for JSON webhooks" \
      org.opencontainers.image.licenses="MIT"
# The files belong to root, and the user below only has to read them.
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
# The base image has no bytecode of the standard library, and the user below could not write it.
# Written here for the modules in use, it saves half of every start and most of a health check.
RUN flowbridge --help
# A number, so that an orchestrator can see for itself that it is not root.
USER 10001:10001
# The default of server.port. A health check needs the port in use, so the deployment has it
# (examples/compose.yaml).
EXPOSE 8000
ENTRYPOINT ["flowbridge", "--config", "/etc/flowbridge/config.yaml"]
