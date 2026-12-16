# Base images are pinned by digest (multi-arch index), so a rebuild gets the
# same bytes on the PC (amd64) and the Pi (arm64). Bump deliberately.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# ---- dependencies: installed from a hash-locked file, nothing else ----
FROM ${PYTHON_IMAGE} AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock /tmp/
RUN pip install --require-hashes --prefix=/install -r /tmp/requirements.lock

# ---- runtime ----
FROM ${PYTHON_IMAGE} AS runtime
# Security fixes released after the pinned base image: Debian packages, and
# pip (hash-pinned, like every other Python package).
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && echo "pip==26.2 --hash=sha256:931c303696af6fa3417112103b1cad26890e5a07eccb5b99783700e33f2b8aad" > /tmp/pip.lock \
    && pip install --no-cache-dir --require-hashes -r /tmp/pip.lock && rm /tmp/pip.lock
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
USER root
COPY requirements-migrate.lock /tmp/
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements-migrate.lock
USER 10001
ENTRYPOINT []
CMD ["python", "-m", "scripts.pg_to_sqlite", "--help"]

# Default target.
FROM runtime
