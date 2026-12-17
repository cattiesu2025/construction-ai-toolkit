FROM python:3.11-slim
RUN pip install uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/core-tools ./packages/core-tools
COPY packages/slack-bot ./packages/slack-bot
RUN uv sync --package slack-bot --no-dev --frozen
# No database: users and tool calls go through the app service (APP_API_URL),
# authenticated with SLACK_BOT_SERVICE_TOKEN on behalf of each Slack user.
CMD ["uv", "run", "--no-sync", "run-slack-bot"]
