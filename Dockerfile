FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d

ARG FEEDGUARD_IMAGE_REVISION=v2.0.0
LABEL org.opencontainers.image.title="FeedGuard" \
      org.opencontainers.image.version="${FEEDGUARD_IMAGE_REVISION}" \
      org.opencontainers.image.description="Single-instance product feed quality reference service"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FEEDGUARD_CONFIG_DIR=/app/configs \
    FEEDGUARD_DB_URL=sqlite:////data/feedguard.db \
    FEEDGUARD_BUNDLE_PATH=/app/artifacts/production \
    FEEDGUARD_TRUSTED_PUBLIC_KEYS=/app/configs/trusted_public_keys.json

WORKDIR /app

RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system feedguard \
    && useradd --system --gid feedguard --home-dir /app feedguard \
    && mkdir -p /data \
    && chown feedguard:feedguard /data

COPY requirements-service.txt ./
RUN python -m pip install --no-cache-dir -r requirements-service.txt

COPY pyproject.toml README.md ./
COPY src ./src
COPY configs ./configs
COPY alembic.ini ./
COPY migrations ./migrations
COPY artifacts/production ./artifacts/production
COPY data/fixtures ./data/fixtures

RUN python -m pip install --no-cache-dir --no-deps . \
    && python -m pip uninstall --yes pip setuptools wheel jaraco.context \
    && chown -R feedguard:feedguard /app

USER feedguard
EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=2)); raise SystemExit(0 if d.get('status') == 'ready' else 1)"

CMD ["python", "-m", "uvicorn", "feedguard.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
