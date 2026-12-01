# Cody HQ API. Pinned base image tag (never `latest`); upgrade deliberately and re-run tests/api. Runs as an unprivileged
# user with a read-only root filesystem (see docker-compose.yml). No port is published: only nginx reaches it, on codyhq-net.
FROM python:3.12.8-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --require-hashes --only-binary=:all: -r requirements.txt
COPY hq_api ./hq_api
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin hq

USER 10001:10001
# One worker with threads: the per-IP rate limiter lives in process memory. No access log: it would carry query strings
# (search words are note content); the app writes its own one-line JSON log without them.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--timeout", "20", \
     "--graceful-timeout", "10", "--limit-request-line", "2048", "--limit-request-fields", "40", \
     "--worker-tmp-dir", "/tmp", "hq_api.wsgi:application"]
