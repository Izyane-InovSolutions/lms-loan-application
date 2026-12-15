# syntax=docker/dockerfile:1
#
# The Django backend and the edge that serves the site, as two targets of one build.
# Build context: the repository root. compose.yaml (in this folder) builds both.
#
#   docker build -f backend/deploy/docker/Dockerfile --target api  -t los-api  .
#   docker build -f backend/deploy/docker/Dockerfile --target site -t los-site .
#
# api   gunicorn (web), and with another command the Celery worker and beat. Same image for all three.
# site  Caddy with the built site (frontend/dist), sending /api and /healthz to Django
#       (Caddyfile.edge), on port 3001.

ARG NODE_VERSION=24
ARG PYTHON_VERSION=3.12

# --- The site -------------------------------------------------------------------------
FROM node:${NODE_VERSION}-alpine AS build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ARG VITE_CRB_ENABLED=false
ARG VITE_MAP_TILE_URL=https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png
ARG VITE_MAP_ATTRIBUTION="&copy; OpenStreetMap contributors"
ARG VITE_REPORT_DEV_ERRORS=
RUN npm run build

# --- Edge: static site + API routing --------------------------------------------------
FROM caddy:2-alpine AS site
COPY --from=build /app/frontend/dist /srv/site
COPY backend/deploy/docker/Caddyfile.edge /etc/caddy/Caddyfile
EXPOSE 3001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3001/healthz >/dev/null || exit 1

# --- Django ---------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS api
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=los.settings \
    NODE_ENV=production \
    LOS_LOCAL_BLOB_DIR=/data/blob
# tzdata so TZ (e.g. Africa/Lusaka) sets the local day the maintenance runs on.
RUN apt-get update && apt-get install -y --no-install-recommends tzdata wget && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/ ./
# The files outside backend/ the API reads at runtime: the bundled logo for emails, and the
# five Swagger UI assets the ZRA UAT page serves (applications/zra_routes.py SWAGGER_ASSETS,
# found through ZRA_SWAGGER_UI_DIR, which defaults to /app/frontend/node_modules/swagger-ui-dist).
COPY frontend/src/assets/Icon.png /app/frontend/src/assets/Icon.png
COPY --from=build ["/app/frontend/node_modules/swagger-ui-dist/swagger-ui.css", \
     "/app/frontend/node_modules/swagger-ui-dist/swagger-ui-bundle.js", \
     "/app/frontend/node_modules/swagger-ui-dist/swagger-ui-standalone-preset.js", \
     "/app/frontend/node_modules/swagger-ui-dist/favicon-16x16.png", \
     "/app/frontend/node_modules/swagger-ui-dist/favicon-32x32.png", \
     "/app/frontend/node_modules/swagger-ui-dist/"]
RUN rm -rf parity tests deploy/rehearsal .venv \
 && useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin los \
 && mkdir -p /data/blob && chown -R los:los /data
USER los
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8000/healthz >/dev/null || exit 1
# 130 s like the proxies: AI checks take up to 85 s. A 20 s drain on shutdown.
CMD ["gunicorn", "los.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "4", \
     "--timeout", "130", "--graceful-timeout", "20", "--access-logfile", "-", "--forwarded-allow-ips", "*"]
