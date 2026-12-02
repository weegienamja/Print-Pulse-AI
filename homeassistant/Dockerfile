FROM python:3.13-slim-bookworm
ARG BUILD_VERSION=1.8.0
ADD https://github.com/weegienamja/Print-Pulse-AI/archive/refs/tags/v${BUILD_VERSION}.tar.gz /tmp/source.tgz
RUN mkdir /app && tar xzf /tmp/source.tgz -C /app --strip-components=1 && rm /tmp/source.tgz
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv && uv sync --locked --no-dev --no-install-project && useradd --uid 10001 --create-home collector
ENV PATH="/app/.venv/bin:${PATH}" PYTHONPATH=/app PRINTPULSE_HOME=/data/workspace PRINTPULSE_HA_OPTIONS=/data/options.json
CMD ["python","deploy/linux_collector.py"]
