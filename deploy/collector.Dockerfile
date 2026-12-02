FROM node:24-bookworm-slim AS ui
WORKDIR /src
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv sync --locked --no-dev --no-install-project && useradd --uid 10001 --create-home collector
COPY migrations migrations
COPY printpulse printpulse
COPY deploy/linux_collector.py deploy/linux_collector.py
COPY --from=ui /src/out frontend/out
RUN install -d -o collector -g collector -m 0700 /data
ENV PATH="/app/.venv/bin:${PATH}" PYTHONPATH=/app PRINTPULSE_HOME=/data PRINTPULSE_FRONTEND=/app/frontend/out
USER collector
VOLUME ["/data"]
EXPOSE 8786
CMD ["python","deploy/linux_collector.py"]
