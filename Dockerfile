# One image for the API (which also serves the console) and the worker.
#   docker build -t incident-investigator .

# --- 1. Build the static console -------------------------------------------
FROM node:22-alpine AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
# Empty API URL = the console calls the API on the same origin.
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_URL=
RUN npm run build

# --- 2. Python runtime -----------------------------------------------------
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
COPY --from=ui /ui/out ./ui/out
RUN useradd --create-home app && mkdir -p data && chown app data
USER app
ENV PATH=/app/.venv/bin:$PATH DATA_SOURCE=replay PORT=8000
EXPOSE 8000
# Hosts such as Render and Hugging Face set PORT; locally it is 8000.
CMD ["sh", "-c", "uvicorn api.main:get_app --factory --host 0.0.0.0 --port ${PORT}"]
