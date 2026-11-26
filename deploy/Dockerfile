# syntax=docker/dockerfile:1.7
# Affût: one image for the web server and for the scheduled commands (docs/INSTALL.md).
#
#     docker compose -f deploy/compose.yaml build                 # from the root of the repository
#     docker build -f deploy/Dockerfile -t affut .                # same, without compose
#     docker build -f deploy/Dockerfile --build-arg WITH_ROUTING=1 -t affut .   # + local routing engine (Valhalla)
#
# Two virtual environments, one per Python project of the repository, built from their uv.lock:
#   /opt/affut/app/.venv   backend (app/, package appart) + the "build" group (shapely, for the region pipeline)
#   /opt/affut/web/.venv   web server (web/, package dash); it imports appart from /opt/affut/app
# Optional: /opt/affut/routing/.venv with pyvalhalla (a few hundred MB), used by the routing steps and drive times.

ARG PYTHON_VERSION=3.14
ARG UV_VERSION=0.13

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# ---------------------------------------------------------------------------------------------------- build stage
FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3
WORKDIR /opt/affut

# dependencies first (cached layer while the lock files do not change)
COPY app/pyproject.toml app/uv.lock app/
COPY web/pyproject.toml web/uv.lock web/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --project app --frozen --no-dev --group build --no-install-project \
 && uv sync --project web --frozen --no-dev --no-install-project

ARG WITH_ROUTING=0
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "$WITH_ROUTING" = "1" ]; then \
        uv venv routing/.venv && uv pip install --python routing/.venv/bin/python pyvalhalla; \
    fi

# the code (see .dockerignore: no var/, no demo/, no secrets, no built data)
COPY . .
# the extension's zip, offered for download by the page ext/ of the server
RUN python3 extension/build.py

# -------------------------------------------------------------------------------------------------- runtime stage
FROM python:${PYTHON_VERSION}-slim AS runtime
# libglib2.0-0: needed by some builds of opencv-python-headless (photo fingerprints of the duplicate detection)
RUN apt-get update \
 && apt-get install -y --no-install-recommends libglib2.0-0 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 affut \
 && useradd --system --uid 10001 --gid affut --home-dir /srv/affut --shell /usr/sbin/nologin affut \
 && mkdir -p /srv/affut/var /srv/affut/data /srv/affut/routing/data \
 && chown -R affut:affut /srv/affut

COPY --from=build --chown=root:root /opt/affut /opt/affut
RUN chmod 0755 /opt/affut/deploy/entrypoint.sh

# affut.toml is looked for at $AFFUT_CONFIG; its relative paths start from its own folder, so the example's
# "./var", "./data", "./routing/data" land in the three volumes of compose.yaml.
ENV AFFUT_CONFIG=/srv/affut/affut.toml \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER affut
WORKDIR /srv/affut
EXPOSE 8767
ENTRYPOINT ["/opt/affut/deploy/entrypoint.sh"]
CMD ["web"]
