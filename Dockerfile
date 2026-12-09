# Golden Radar: one image with the service, the knowledge base, the archive and the trained model.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
RUN pip install --no-cache-dir uv

# the same library versions as in development (uv.lock): the trained model loads as is
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

COPY config ./config
COPY data/archive ./seed/archive
COPY data/model ./seed/model
COPY data/reports ./seed/reports

ENV PATH="/app/.venv/bin:$PATH" GOLDEN_RADAR_CONFIG=/app/config GOLDEN_RADAR_DATA=/app/data
EXPOSE 8000
# the volume keeps the database; the archive, the model and the reports are copied into it on the first start
CMD ["sh", "-c", "mkdir -p /app/data && cp -rn /app/seed/. /app/data/ && golden-radar init && golden-radar serve --host 0.0.0.0 --port 8000"]
