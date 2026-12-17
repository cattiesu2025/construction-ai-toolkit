FROM python:3.11-slim
RUN pip install uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/core-tools ./packages/core-tools
COPY packages/mcp-server ./packages/mcp-server
RUN uv sync --package construction-mcp-server --no-dev --frozen
# No database and no data: every call goes to the app service (APP_API_URL)
# with the caller's API key.
CMD ["uv", "run", "--no-sync", "construction-mcp"]
