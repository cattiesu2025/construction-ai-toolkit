FROM python:3.11-slim
RUN pip install uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/core-tools ./packages/core-tools
COPY packages/slack-bot ./packages/slack-bot
COPY data ./data
COPY config ./config
RUN uv sync --package slack-bot --no-dev --frozen
# Apply migrations (and seed an empty DB) on start, then run the service.
# DATABASE_URL picks the backend; without it a SQLite file inside the container is used.
CMD ["sh", "-c", "uv run --no-sync construction-db init && exec uv run --no-sync run-slack-bot"]
