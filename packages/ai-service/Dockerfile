FROM python:3.11-slim
RUN pip install uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/core-tools ./packages/core-tools
COPY packages/ai-service ./packages/ai-service
COPY data ./data
RUN uv sync --package construction-ai-service --no-dev --frozen
EXPOSE 8100
# Migrate this service's own database (and load the reference data into an empty
# one), then serve. Project data comes from the app service (APP_API_URL).
CMD ["sh", "-c", "uv run --no-sync construction-db init && exec uv run --no-sync construction-ai-service"]
