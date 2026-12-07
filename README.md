# Construction AI Toolkit

> **PulseBuild AI Platform** — Three-surface LLM agent system for construction project risk management.

Built to demonstrate production-grade Agent, MCP Server, and Slack Bot engineering:

| Project | What it proves | Local | Cloud |
|---------|---------------|-------|-------|
| **A: Delay Detection Agent** | Proactive Agent, Tool Use, Eval, observability | `uv run run-delay-agent` | — |
| **B: Construction MCP Server** | Protocol-layer abstraction, Tool/Resource/Prompt primitives, Bearer auth | `uv run construction-mcp` | Docker (HTTP) |
| **C: Slack Bot** | Interactive Claude API tool use, role-based access control | `uv run run-slack-bot` | Docker (Worker) |

All three surfaces share a single `core-tools` business-logic package — written once, consumed three times. User-facing surfaces (Slack, MCP) also share one **authorization layer** (`core_tools.authz`), so the access policy is defined once and enforced identically everywhere.

---

## Architecture

```
construction-ai-toolkit/
├── packages/
│   ├── core-tools/          # Shared business logic, SQL data layer + migrations, authz / audit
│   ├── delay-agent/         # Project A — proactive daily scheduled agent
│   ├── mcp-server/          # Project B — MCP server for Claude Desktop / Cursor
│   └── slack-bot/           # Project C — interactive Slack bot with role-based access
├── config/users.json        # Users, roles, project/crew scope, hashed API keys
├── data/                    # Sample dataset (CSV/JSON) seeded into the database
├── docker-compose.yml       # PostgreSQL + MCP server (+ Slack bot) local stack
├── evals/                   # 20-case eval suite with LLM-as-judge
└── tests/                   # unit + HTTP integration tests
```

### Project A — Delay Detection Agent

```
APScheduler (daily 7:00 AM)
        ↓
  Claude Agent (claude-sonnet-4-6)
        ↓ Tool Use loop (max 10 iterations)
  ┌─────────────────────────────────────┐
  │ get_schedule_data   → SQL (tasks)   │
  │ analyze_progress_gap → statistics   │
  │ check_weather_impact → Open-Meteo   │
  │ get_history_delays  → SQL (history) │
  │ send_slack_alert    → Slack webhook │
  └─────────────────────────────────────┘
```

### Project B — MCP Server

```
Claude Desktop / Cursor / Claude Code
        ↓ stdio (local, identity = MCP_USER_ID)
        ↓ OR streamable-http + Authorization: Bearer <api key>
  Construction MCP Server
  ├── Auth: API key → user (SHA-256 hashed at rest), 401 + RFC 9728 metadata otherwise
  ├── tools/list filtered per role; every call / resource / prompt authorized
  ├── Tools (5):     find_defects_by_type, check_compliance, lookup_regulation,
  │                  get_schedule_data, analyze_progress_gap
  ├── Resources (3): project://{id}, schedule://{id}, compliance://{id}
  └── Prompts (2):   daily_report_template, risk_assessment_template
        ↓
  core-tools package (shared with Projects A & C)
```

Transport is selected automatically: stdio when run locally, `streamable-http` when `PORT` is set. HTTP mode **always** requires a Bearer API key — there is no unauthenticated HTTP mode.

### Project C — Slack Bot

```
User @mentions bot in Slack
        ↓ Socket Mode (no public URL needed)
  slack-bolt App
        ↓
  Slack ID → user (config/users.json: admin / pm / worker)
        ↓
  Claude API (claude-opus-4-7) + role-filtered tool definitions
        ↓ Tool Use loop
  ┌─────────────────────────────────────────────┐
  │ get_schedule_data    → schedule + crew filter│
  │ analyze_progress_gap → task deviation        │
  │ get_all_defects      → defect summary        │  ← pm / admin only
  │ find_defects_by_type → filtered defects      │  ← pm / admin only
  │ check_compliance     → compliance status     │  ← pm / admin only
  │ lookup_regulation    → regulation search     │  ← pm / admin only
  └─────────────────────────────────────────────┘
        ↓
  Natural language reply → Slack channel
```

---

## Access Control (shared by Slack bot and MCP server)

Every user-initiated tool call goes through `core_tools.authz.guarded_call`, which runs three checks and writes an audit event either way:

1. **Authentication** — Slack user ID or MCP API key / `MCP_USER_ID` must map to an enabled user in `config/users.json`. Unknown → denied (fail closed).
2. **Role permission (RBAC)** — the role must allow the tool.
3. **Data scope** — `project_id` / `task_id` must be in the user's assigned projects; workers only see tasks of their own crew (schedule results are filtered and totals recomputed so other crews' data doesn't leak).

| Tool | admin | pm | worker |
|------|-------|----|--------|
| Schedule & progress | ✅ all projects | ✅ assigned projects | ✅ assigned projects, own crew only |
| Defects | ✅ | ✅ assigned projects | — |
| Compliance / regulations | ✅ | ✅ assigned projects | — |

The LLM is only *offered* the tools a role allows, but that is a UX nicety, not the control: if the model (or a prompt-injected request) calls anything else, `authz` rejects it and the model receives an `Access denied` tool error.

**Users** (`config/users.json`, path overridable with `USERS_FILE`; reloaded on change):

```json
{ "id": "bob.worker", "role": "worker", "crew": "Alpha Crew",
  "projects": ["PRJ-001"], "slack_id": "UWORKER01", "api_key_sha256": ["…"] }
```

Set `"disabled": true` to revoke a user (and all their API keys) immediately.

**Issue an MCP API key** (printed once; only its SHA-256 hash is stored):

```bash
uv run construction-mcp-keygen sarah.chen
```

**Audit log** — one JSON line per decision in `logs/audit.jsonl` (`AUDIT_LOG_FILE`, or `-` for stderr):

```json
{"ts": "…", "surface": "mcp", "user_id": "bob.worker", "role": "worker", "action": "tool",
 "target": "check_compliance", "args": {"project_id": "PRJ-001"}, "decision": "deny",
 "reason": "role 'worker' may not call 'check_compliance'", "duration_ms": null, "result_size": null}
```

---

## Quick Start

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) — `curl -LsSf https://astral.sh/uv/install.sh | sh`

### Setup

```bash
git clone <repo-url> && cd construction-ai-toolkit
uv sync --all-packages
cp .env.example .env
# Edit .env — fill in ANTHROPIC_API_KEY, SLACK_WEBHOOK_URL,
#             SLACK_BOT_TOKEN, SLACK_APP_TOKEN

# Create the database (SQLite at data/construction.db unless DATABASE_URL is set)
uv run construction-db init
```

### Run Project A — Delay Agent (one-shot)

```bash
uv run python -c "
from delay_agent.agent import run_delay_agent
result = run_delay_agent('PRJ-001')
print(result['summary'])
print(f'Cost: \${result[\"token_usage\"][\"estimated_cost_usd\"]:.4f}')
"
```

### Run Project A — Eval Suite

```bash
# Run all 20 eval cases (takes ~15 min, costs ~$1.50)
uv run run-eval

# Quick validation — first 3 cases only
uv run run-eval 3
```

### Run Project B — MCP Server

```bash
# Start MCP server (stdio mode) as a user from config/users.json
MCP_USER_ID=sarah.chen uv run construction-mcp

# Or HTTP mode — every request needs Authorization: Bearer <key>
PORT=8000 uv run construction-mcp

# Test with MCP Inspector (requires Node.js)
npx @modelcontextprotocol/inspector uv run construction-mcp
```

### Run Project C — Slack Bot

```bash
# Start bot (Socket Mode — no public URL needed)
uv run run-slack-bot

# In Slack, @mention the bot in any channel it's added to:
# @Construction Alert Bot PRJ-001 今天有什么风险?
# @Construction Alert Bot PRJ-003 check compliance status
```

**Setup:** Go to [api.slack.com/apps](https://api.slack.com/apps) → your app → add scopes `app_mentions:read` + `chat:write`, enable Socket Mode, subscribe to `app_mention` event. Add a user with your Slack user ID (`slack_id`) to `config/users.json`.

### Run Tests

```bash
uv run python -m pytest tests/ -v
```

---

## Database

All tools read from a relational database through `core_tools.data_layer` — parameterised SQLAlchemy Core queries that filter and aggregate in the database (e.g. defect counts by severity are a `GROUP BY`, not a Python loop).

| | |
|---|---|
| Backends | **PostgreSQL** (docker compose / production) · **SQLite** (zero-setup default, tests) — chosen by `DATABASE_URL` |
| Schema | `core_tools/schema.py`: 6 tables with foreign keys, `CHECK` constraints (enums, progress 0–100, date order, no self-dependency) and query-path indexes |
| Migrations | Alembic (`core_tools/migrations/`); a test fails if `schema.py` and the migrations drift apart |
| Dependencies | task graph stored as an edge table (`task_dependencies`), not a JSON file |
| Seed data | `data/*.csv` + `task_dependencies.json`, loaded by `construction-db seed` |

```bash
uv run construction-db init      # migrate to head; seed if empty (safe to run repeatedly)
uv run construction-db upgrade   # apply new migrations only
uv run construction-db reset     # drop, migrate, reseed
uv run construction-db current   # show applied revision

# Point everything at Postgres instead of SQLite
export DATABASE_URL=postgresql+psycopg://construction:construction@localhost:5433/construction
```

Containers run `construction-db init` on start; on PostgreSQL it holds an advisory lock, so several services starting together don't race each other's migrations.

Run the test suite against Postgres with `TEST_DATABASE_URL=… uv run python -m pytest` (default: a temporary SQLite file).

---

## Run in Docker

```bash
docker compose up -d --build                  # PostgreSQL + MCP server at http://localhost:8000/mcp
docker compose --profile slack up -d --build  # + Slack bot (needs SLACK_* / ANTHROPIC_API_KEY in .env)
```

Each surface also has its own Dockerfile (build from the repo root; the image needs `core-tools`, `data/` and `config/`).

| Service | Type | Dockerfile | Env |
|---------|------|-----------|-----|
| `slack-bot` | Worker (no public port) | `packages/slack-bot/Dockerfile` | `ANTHROPIC_API_KEY`, `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `DATABASE_URL` |
| `mcp-server` | HTTP service | `packages/mcp-server/Dockerfile` | `PORT`, `MCP_PUBLIC_URL`, `DATABASE_URL`, optional `AUDIT_LOG_FILE=-` |

```bash
docker build -f packages/mcp-server/Dockerfile -t construction-mcp .
docker run -p 8000:8000 -e PORT=8000 construction-mcp
```

Clients connect to `http://<host>:8000/mcp` with header `Authorization: Bearer <api key>`, e.g. Claude Code:

```bash
claude mcp add --transport http construction http://localhost:8000/mcp --header "Authorization: Bearer cat_…"
```

---

## Claude Desktop Integration (Local)

Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "construction": {
      "command": "uv",
      "args": [
        "--directory", "/absolute/path/to/construction-ai-toolkit",
        "run", "--package", "construction-mcp-server", "construction-mcp"
      ],
      "env": { "MCP_USER_ID": "sarah.chen" }
    }
  }
}
```

Restart Claude Desktop → the tools that user's role allows appear in the tool menu. Without `MCP_USER_ID` every call is denied.

**Example prompts after connecting:**

- `@project://PRJ-001 What are the biggest risks on this project today?`
- Select `/risk_assessment_template` → enter PRJ-003 → full risk report
- Select `/daily_report_template` → enter PRJ-005 → client-ready daily report

---

## Eval Results

20 test scenarios (10 should-alert, 10 should-not-alert) judged by LLM-as-judge across 3 dimensions:

| Metric | Score |
|--------|-------|
| Correctness (severity classification) | **100%** (3-case pilot) |
| Specificity (cites exact data) | **100%** |
| Actionability (concrete next steps) | **100%** |
| Avg iterations per project | 4.3 |
| Avg cost per project scan | $0.06 |

---

## Key Design Decisions

**Why 5 separate tools instead of 1?**
Single-responsibility + let the agent decide call order. A `do_everything()` tool is a script, not an agent.

**Why Open-Meteo instead of OpenWeather?**
Free with no API key required, sufficient accuracy for 7-day construction risk window.

**Why not LangChain?**
Direct Anthropic SDK gives full control over the tool loop, error handling, and token tracking. No hidden abstractions to debug in production.

**Why MCP Tools vs Resources vs Prompts?**
Tools = LLM-driven, stateful. Resources = user-referenced, read-only context. Prompts = user-selected workflow starters. Using all three shows understanding of the full protocol, not just tool wrapping.

**Prompt Caching**
System prompt marked `cache_control: ephemeral` — saves ~85% tokens on repeated runs to the same model instance.

---

## Cost Reference

| Operation | Model | Avg Cost |
|-----------|-------|----------|
| Single project scan | claude-sonnet-4-6 | $0.03–$0.07 |
| Full 10-project daily run | claude-sonnet-4-6 | ~$0.50 |
| Eval (20 cases × 2 calls) | claude-sonnet-4-6 | ~$1.50 |

---

## Project Structure

```
packages/core-tools/src/core_tools/
├── authz.py           # Principal, user directory, RBAC + project/crew scope, guarded_call
├── audit.py           # JSON-lines audit trail
├── registry.py        # Tool name → function (single source for all surfaces)
├── db.py              # Engine from DATABASE_URL (Postgres / SQLite)
├── schema.py          # Tables, FKs, CHECK constraints, indexes
├── migrations/        # Alembic env + versions/
├── data_layer.py      # Parameterised SQL queries → plain dicts
├── seed.py            # Load sample CSV/JSON dataset
├── dbcli.py           # construction-db CLI (init / upgrade / seed / reset)
├── dependencies.py    # get_task_dependencies (cascade risk)
├── schedule.py        # get_schedule_data, analyze_progress_gap
├── weather.py         # check_weather_impact (Open-Meteo)
├── history.py         # get_history_delays
├── compliance.py      # check_compliance, lookup_regulation
└── defects.py         # find_by_type, get_all_for_project

packages/delay-agent/src/delay_agent/
├── agent.py           # Main tool-use loop with iteration safeguard
├── prompts.py         # System prompt
├── notifier.py        # Slack webhook sender
├── scheduler.py       # APScheduler daily runner
└── config.py          # .env loader

packages/mcp-server/src/construction_mcp/
├── server.py          # SecureFastMCP: auth, per-role tool list, guarded primitives, keygen CLI
├── tools.py           # MCP tool wrappers
├── resources.py       # project://, schedule://, compliance:// handlers
└── prompts.py         # daily_report, risk_assessment templates

packages/slack-bot/src/slack_bot/
├── bot.py             # Slack App entry point (Socket Mode)
├── handler.py         # Claude API agentic loop
├── dispatcher.py      # Tool execution via core_tools.authz
├── tool_defs.py       # Anthropic tool schemas + role filter
├── roles.py           # Slack user ID → Principal (shared user directory)
└── config.py          # .env loader
```
