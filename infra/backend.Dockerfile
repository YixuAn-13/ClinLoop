FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY pyproject.toml README.md alembic.ini ./
COPY apps/__init__.py apps/__init__.py
COPY apps/api/ apps/api/
COPY apps/mcp_server/ apps/mcp_server/
COPY apps/worker/ apps/worker/
COPY packages/ packages/
COPY eval/ eval/
COPY infra/migrations/ infra/migrations/
COPY infra/serve_mcp.py infra/serve_mcp.py
COPY scripts/run_demo.py scripts/run_demo.py

RUN python -m pip install --no-cache-dir .
