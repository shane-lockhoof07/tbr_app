# Base images are pinned by digest (multi-arch index), so a rebuild gets the
# same bytes on the PC (amd64) and the Pi (arm64). Bump deliberately.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:83a3d520b9b3bb2e3e81f8fec33f263e4f51c64f08673e16aba0830a2d4a5a4b

# ---- dependencies: installed from a hash-locked file, nothing else ----
FROM ${PYTHON_IMAGE} AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock /tmp/
RUN pip install --require-hashes --prefix=/install -r /tmp/requirements.lock

# The one-off migrate target's extra packages (built only with --target migrate).
FROM deps AS deps-migrate
COPY requirements-migrate.lock /tmp/
RUN pip install --require-hashes --prefix=/install-migrate -r /tmp/requirements-migrate.lock

# ---- runtime ----
FROM ${PYTHON_IMAGE} AS runtime
# Security fixes released after the pinned base image: Debian packages. No
# pip: the packages come from the deps stage, and pip (with the spare copy in
# ensurepip) only brought old bundled libraries that scanners flag.
# rsync fetches e-books (Project Gutenberg's mirrors are rsync only).
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends rsync \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y -q pip && rm -rf /usr/local/lib/python3*/ensurepip
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    DATABASE_URL=sqlite+aiosqlite:////data/tbr.db
COPY --from=deps /install /usr/local
WORKDIR /app
COPY app ./app
COPY alembic.ini docker-entrypoint.sh ./
COPY alembic ./alembic
COPY seed ./seed
COPY scripts ./scripts

ARG VERSION=dev
ENV APP_VERSION=${VERSION}

# Runs as an unprivileged user. /data is the only writable path it needs; in
# Kubernetes it is a volume and the root filesystem can be read-only.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin tbr \
    && mkdir -p /data && chown tbr:tbr /data && chmod +x docker-entrypoint.sh
USER 10001
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" || exit 1

ENTRYPOINT ["./docker-entrypoint.sh"]
# No --proxy-headers: the client address is derived in app/auth/sessions.py
# from exactly FORWARDED_HOPS trusted proxies, not whatever a client sends.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

# ---- one-off: Postgres -> SQLite (scripts/pg_to_sqlite.py) ----
# Build with --target migrate; the default build never includes it.
FROM runtime AS migrate
COPY --from=deps-migrate /install-migrate /usr/local
ENTRYPOINT []
CMD ["python", "-m", "scripts.pg_to_sqlite", "--help"]

# Default target.
FROM runtime
