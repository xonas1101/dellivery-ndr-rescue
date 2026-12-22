# One deployable service: FastAPI (uvicorn, one worker) on $PORT, serving the frontend's static
# export too (B-11). Secrets come from the host's environment only: no .env is ever copied in.

# ---- Stage 1: the frontend static export (Next.js `output: "export"`). Only `out/` leaves it.
# Node 26 matches CI's frontend job; `npm ci` installs exactly package-lock.json (reproducible).
FROM node:26-slim AS frontend
ENV NEXT_TELEMETRY_DISABLED=1 \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    NPM_CONFIG_AUDIT=false
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build && test -f out/index.html && test -f out/console/index.html && test -f out/chat/index.html

# ---- Stage 2: the Python service. No Node, no node_modules: only the built files are copied.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    FRONTEND_DIR=/app/frontend/out

WORKDIR /app/backend

COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY backend/app ./app
COPY --from=frontend /frontend/out /app/frontend/out

RUN useradd --create-home --uid 10001 app && chown -R app:app /app
USER app

EXPOSE 8000

# exec: uvicorn gets SIGTERM directly; --workers 1: in-process locks and the scheduler
# assume a single process (docs/DEPLOY.md, "Single instance").
# --proxy-headers: the scheme (X-Forwarded-Proto) comes from the proxies in FORWARDED_ALLOW_IPS
# (default: none but localhost; Render sets "*" in render.yaml, its proxy being the only way in).
# The CSRF Origin check and HSTS need the https scheme. The auth-failure limiter takes the client
# IP from AUTH_TRUSTED_PROXY_HOPS instead (docs/CONTRACTS.md C6.0), never from uvicorn's choice.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
