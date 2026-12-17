# Construction AI Toolkit

> Three-surface LLM agent system for construction project risk management.

Built to demonstrate production-grade Agent, MCP Server, and Slack Bot engineering:

| Project | What it proves | Local | Cloud |
|---------|---------------|-------|-------|
| **A: Delay Detection Agent** | Proactive Agent, Tool Use, Eval, observability | `uv run run-delay-agent` | — |
| **B: Construction MCP Server** | Protocol-layer abstraction, Tool/Resource/Prompt primitives, Bearer auth | `uv run construction-mcp` | Docker (HTTP) |
| **C: Slack Bot** | Interactive Claude API tool use, role-based access control | `uv run run-slack-bot` | Docker (Worker) |

All surfaces share a single `core-tools` business-logic package, served by the AI service. User-facing surfaces (web, Slack, MCP) all go through one **app service** (`web/api`) that owns users and project data and decides every access, so the policy is defined once and enforced identically everywhere.

---

## Architecture

Two services, each owning its own database; every user-facing surface goes through one gateway.

```
 Web (React)   Slack bot   MCP clients (Claude Desktop / Code / Cursor)
      │  JWT        │ service token +          │ Bearer API key
      │             │ X-On-Behalf-Of           │
      ▼             ▼                          ▼
 ┌────────────────────────────────────────────────────────────┐
 │ App service — web/api (NestJS)        DB: construction_app │
 │  projects · tasks · dependencies · defects · compliance    │
 │  users · project scope · API keys · audit log              │
 │  ▸ authenticates every caller, decides every permission    │
 │  ▸ /api/tools/:name  tool gateway: authorize → run → scope → audit
 │  ▸ /api/internal/*   read-only project data for the AI service
 └──────────┬──────────────────────────────────▲──────────────┘
   X-Service-Token                     INTERNAL_API_TOKEN
            ▼                                  │
 ┌────────────────────────────────────────────────────────────┐
 │ AI service — packages/ai-service (FastAPI) DB: construction_ai
 │  delay benchmarks · climate · duration quantiles ·         │
 │  regulation corpus + embeddings                            │
 │  ▸ runs the analysis tools (core-tools) and /insights      │
 │  ▸ never sees users or permissions                         │
 └────────────────────────────────────────────────────────────┘
```

```
construction-ai-toolkit/
├── web/
│   ├── api/                 # App service: NestJS + Prisma (schema, migrations, seed), policy, gateway
│   └── client/              # Site Control web app (React + Vite)
├── packages/
│   ├── core-tools/          # Analysis tools, AI database (Alembic), project_source, app_client
│   ├── ai-service/          # FastAPI wrapper: POST /tools/{name}, POST /insights/{id}
│   ├── delay-agent/         # Project A — proactive daily scheduled agent
│   ├── mcp-server/          # Project B — MCP server for Claude Desktop / Cursor
│   └── slack-bot/           # Project C — interactive Slack bot with role-based access
├── config/users.json        # Initial users loaded by the app service's seed
├── data/                    # Sample dataset (CSV/JSON) and reference data
├── docker/initdb/           # Creates the second database in the Postgres container
├── docker-compose.yml       # db + api + ai-service + client + MCP server (+ Slack bot)
├── evals/                   # 20-case eval suite with LLM-as-judge
└── tests/                   # Python unit + HTTP integration tests (web/api has its own Jest suite)
```

Why split this way: the data people edit (tasks, permissions) and the data models are trained or tuned on (benchmarks, regulation embeddings) change for different reasons, at different rates, with different migration tools — Prisma Migrate for the app, Alembic for the AI side. Access control lives in exactly one place, next to the data it protects, so no Python process can be misconfigured into leaking a project.

### Project A — Delay Detection Agent

Code decides, the LLM explains. Severity and the alert are produced by
deterministic, unit-tested rules; the LLM only turns the findings into a
readable alert, and its output is validated before anything is sent.

```
APScheduler (daily 7:00 AM)
        ↓
  core_tools.risk — deterministic grading
  ├── CPM forward/backward pass over the dependency graph (core_tools.cpm)
  │     total / free float per task, forecast finish from current velocity,
  │     cascade risk = forecast slip vs float (does it move the project end date?)
  ├── progress gap + own overrun vs historical P90 (DSLIB, rain-adjusted) per in-progress task
  ├── open defects (severity, cost to fix)
  ├── compliance (non-compliant approvals, WHS)
  └── Monte Carlo forecast over every unfinished task, started or not
        (P(late) ≥ 50% → MEDIUM, ≥ 70% → HIGH; names the tasks driving the end date)
        ↓  severity + findings with evidence (same input → same output)
  ReAct root-cause investigation (severity ≥ HIGH, INVESTIGATE_THRESHOLD)
  ├── reason → call a read-only tool → observe → decide the next check
  │     schedule, progress gap, dependencies/float, defects, history, compliance
  ├── follows the dependency chain upstream ("T003 is late because D001 on T001…")
  └── grounding guard: every cause must cite IDs that exist AND were retrieved
        in this loop — anything else is dropped, never shown to the site team
        ↓  verified root causes
  LLM (AGENT_MODEL: Claude or a local model via Ollama) — explanation
        ↓  JSON {headline, summary, actions}
  Output guards → retry with the list of problems → template fallback
  ├── valid JSON with the required fields
  ├── cites every driver of the severity (task / defect / regulation IDs)
  ├── no invented IDs, no contradicting severity
        ↓
  Code sends the Slack alert when severity ≥ MEDIUM
```

`AGENT_MODE=autonomous` keeps the original design for comparison: the LLM
drives the tools in a loop, applies the rubric from its prompt and decides
whether to call `send_slack_alert` itself. `--model rules` runs the hybrid
pipeline with no LLM at all (template explanation, $0).

**Where ReAct fits — and where it doesn't.** Grading and alerting are fixed
procedures with a fixed rubric, so they are a workflow in code. Root-cause
analysis is open-ended — which record to check next depends on what the last
one showed — so that step is a ReAct agent. It is boxed in: read-only tools, an
iteration cap, and a grounding check on its answer; it can make the alert more
useful but it cannot suppress or change it.

**Why the split:** in the autonomous design the small local models often
reached the right conclusion in text and then never called the alert tool, or
stopped after one or two tool calls and graded from partial evidence. Those are
decisions that don't need a language model, so they moved into code, where
they are reproducible and testable; the model does what it is good at —
explaining and proposing actions — and is checked when it does.

**The two designs side by side.** Purple steps are decided by the LLM, teal
steps run as code.

Autonomous (`AGENT_MODE=autonomous`): the LLM makes every decision, including
whether the alert goes out.

```mermaid
flowchart TD
    A[Trigger: project ID + today] --> B[LLM picks the next tool<br/>ReAct loop, max 10 turns]
    B <--> T[Read-only tools<br/>schedule, defects, compliance, ...]
    B --> C[LLM grades severity<br/>rubric in the prompt]
    C --> D{LLM decides whether<br/>to call send_slack_alert}
    D -->|calls it| E[Alert sent<br/>severity chosen by the LLM]
    D -->|does not| F[Text report only<br/>alert can be missed or claimed]
    classDef llm fill:#EEEDFE,stroke:#534AB7,color:#3C3489
    classDef code fill:#E1F5EE,stroke:#0F6E56,color:#085041
    class B,C,D llm
    class T code
```

Hybrid (default): code grades and alerts. The ReAct agent investigates root
causes, and its output is checked before anyone sees it.

```mermaid
flowchart TD
    A[Trigger: project ID + today] --> R[Rules grade the project<br/>schedule, CPM, defects, compliance, Monte Carlo forecast]
    R --> Q{Severity ≥ HIGH?}
    Q -->|yes| I[ReAct root-cause investigation<br/>cannot change the severity]
    I <--> T[Read-only tools<br/>defects, dependencies, history, ...]
    I --> G[Grounding check<br/>drop causes with no retrieved evidence]
    G --> X[LLM writes the explanation<br/>guards, retry, template fallback]
    Q -->|no| X
    X --> S{Severity ≥ MEDIUM?}
    S -->|yes| AL[Code sends the Slack alert<br/>severity from the rules]
    S -->|no| N[No alert]
    classDef llm fill:#EEEDFE,stroke:#534AB7,color:#3C3489
    classDef code fill:#E1F5EE,stroke:#0F6E56,color:#085041
    class I,X llm
    class R,Q,T,G,S,AL code
```

### Project B — MCP Server

```
Claude Desktop / Cursor / Claude Code
        ↓ stdio (local, identity = MCP_API_KEY)
        ↓ OR streamable-http + Authorization: Bearer <api key>
  Construction MCP Server  (no data, no user list)
  ├── Auth: key checked by the app service (/api/auth/me), 401 + RFC 9728 metadata otherwise
  ├── tools/list filtered to the caller's tools; every call / resource / prompt goes
  │   through the app service's gateway with the caller's key
  ├── Tools (9):     list_projects, find_defects_by_type, check_compliance, lookup_regulation,
  │                  get_schedule_data, analyze_progress_gap, forecast_project,
  │                  search_regulations, get_regulation_clause
  ├── Resources (4): project://{id}, schedule://{id}, compliance://{id}, regulation://{clause_id}
  └── Prompts (2):   daily_report_template, risk_assessment_template
        ↓
  App service gateway → AI service (core-tools)
```

Transport is selected automatically: stdio when run locally, `streamable-http` when `PORT` is set. HTTP mode **always** requires a Bearer API key — there is no unauthenticated HTTP mode.

### Project C — Slack Bot

```
User @mentions bot in Slack
        ↓ Socket Mode (no public URL needed)
  slack-bolt App
        ↓
  Slack ID → user (app service, via service token + X-On-Behalf-Of)
        ↓
  LLM provider (BOT_MODEL: Claude or local) + role-filtered tool definitions
        ↓ Tool Use loop
  ┌─────────────────────────────────────────────┐
  │ get_schedule_data    → schedule + crew filter│
  │ analyze_progress_gap → task deviation        │
  │ get_all_defects      → defect summary        │  ← pm / admin only
  │ find_defects_by_type → filtered defects      │  ← pm / admin only
  │ check_compliance     → compliance status     │  ← pm / admin only
  │ lookup_regulation    → regulation register   │  ← pm / admin only
  │ search_regulations   → WHS regulation text   │  ← all roles (public law)
  │ get_regulation_clause→ one full regulation   │  ← all roles
  └─────────────────────────────────────────────┘
        ↓
  Natural language reply → Slack channel
```

---

## Access Control (one gateway for every surface)

The app service (`web/api`) decides every access, for the web app, the Slack bot and the MCP server alike. Roles are data: admins create roles and tick their permissions on the web Permissions page (`roles`, `role_permissions`); users, their projects and API keys are rows in `construction_app` too. What each permission means — and which ones a crew-scoped role may never hold — is code in `web/api/src/domain/policy.ts`. Each agent tool call goes through `POST /api/tools/:name`:

1. **Authentication** — a web JWT, a personal API key (`cat_…`, SHA-256 at rest), or the Slack bot's service token acting for a linked Slack user. The user is re-read from the database on every request, so disabling a user or revoking a key takes effect at once. Unknown → 401 (fail closed).
2. **Role permission (RBAC)** — the user's role must grant the tool. The built-in `admin` role always holds every permission, so nobody can lock everyone out.
3. **Data scope** — `project_id` / `task_id` must be in the user's projects; the tool then runs on the AI service, and the result is filtered (other projects dropped from `list_projects`, other crews' tasks from a worker's schedule, totals recomputed).
4. **Audit** — every decision, allowed or denied, is a row in `audit_events` (web Audit page, `GET /api/audit`).

Default roles (editable; add your own, e.g. a safety officer with defects and compliance but no task editing):

| Tool | admin | pm | worker |
|------|-------|----|--------|
| Schedule & progress | ✅ all projects | ✅ assigned projects | ✅ assigned projects, own crew only |
| Defects, compliance, forecast | ✅ | ✅ assigned projects | — |
| Regulation search (public law) | ✅ | ✅ | ✅ |

A role can be **crew-scoped** (users need a crew and only see and update that crew's tasks). Permissions whose data covers every crew — defects, compliance, forecasts, editing the plan, admin pages — cannot be granted to a crew-scoped role; the page greys them out and the API refuses them.

The LLM is only *offered* the tools a role allows, but that is a UX nicety, not the control: if the model (or a prompt-injected request) calls anything else, the gateway rejects it and the model receives an `Access denied` tool error.

**Users and keys** are managed on the web Permissions page (admins), or:

```bash
npm run keygen --workspace api -- sarah.chen   # in web/: prints a key once; only its hash is stored
```

`config/users.json` only seeds the first users into an empty database.

---

## Model Providers (Claude or self-hosted)

Construction data — budgets, defects, compliance findings — is often contractually sensitive. Every agent surface therefore runs through a provider-neutral layer (`core_tools/llm.py`) and can use either Claude or a model hosted on your own hardware:

| Spec (`AGENT_MODEL` / `BOT_MODEL` / `--model`) | Backend | Data leaves the machine? |
|---|---|---|
| `anthropic:claude-sonnet-4-6` (or bare `claude-…`) | Anthropic SDK, prompt caching on the system prompt | yes |
| `ollama:qwen2.5:7b` | Ollama `/api/chat` (`OLLAMA_BASE_URL`, `OLLAMA_NUM_CTX`) | no |

- **One loop, two wire formats.** The conversation is kept as provider-neutral turns; each provider converts it (Claude: `tool_use` / batched `tool_result` blocks; Ollama: `tool_calls` / `role: tool`). Claude's own assistant content is replayed verbatim so thinking blocks stay valid.
- **Tool calls are validated before execution** against each tool's JSON schema (missing/unknown arguments, types, enums). Invalid calls go back to the model as errors and are counted — small models make these mistakes far more often.
- **Text-embedded tool calls are recovered.** Local models sometimes print `{"name": …, "arguments": …}` as text instead of a tool call; the Ollama provider detects this and counts it separately.
- Authorization (Slack bot) is unchanged: tools are still offered per role and every call still goes through the app service's gateway.

```bash
ollama pull qwen2.5:7b && ollama serve
AGENT_MODEL=ollama:qwen2.5:7b uv run run-delay-agent PRJ-001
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

# Easiest: the whole stack in Docker (see Run in Docker)
docker compose up -d --build

# Or run the services yourself against the compose database:
docker compose up -d db
(cd web && npm install && cp api/.env.example api/.env \
   && npm run prisma:migrate --workspace api && npm run prisma:seed --workspace api)
export DATABASE_URL=postgresql+psycopg://construction:construction@localhost:5433/construction_ai
uv run construction-db init                     # AI service database
uv run construction-ai-service                  # :8100 (APP_API_URL, INTERNAL_API_TOKEN, AI_SERVICE_TOKEN from .env)
(cd web && npm run dev)                         # api :3001, web :5173
```

Without `APP_API_URL`, the Python tools read projects from the bundled sample in `data/` instead of the app service — handy for evals and offline work.

### Run Project A — Delay Agent (one-shot)

```bash
uv run run-delay-agent PRJ-001                              # AGENT_MODEL (default: Claude Sonnet 4.6)
uv run run-delay-agent PRJ-001 --model ollama:qwen2.5:7b   # fully local
uv run run-delay-agent PRJ-001 --model rules               # rules only, no LLM
uv run run-delay-agent PRJ-001 --mode autonomous           # LLM-driven baseline
```

### Run Project A — Eval Suite

```bash
# Run all 20 eval cases on the configured agent model
uv run run-eval

# Quick validation — first 3 cases only, on a local model
uv run run-eval 3 --model ollama:qwen2.5:7b

# Deterministic rules only, no judge: free, instant
uv run run-eval --model rules --no-judge

# The LLM-driven baseline, for before/after comparison
uv run run-eval --model ollama:qwen2.5:7b --mode autonomous

# Side-by-side table of every run in evals/results/ (also written to evals/COMPARISON.md)
uv run python evals/compare.py
```

The judge is pinned to `JUDGE_MODEL` (default Claude Sonnet 4.6) so different agent models are graded by the same grader. `JUDGE_MODEL=claude-cli:sonnet` grades through the local `claude --print` CLI instead, on your Claude subscription rather than API billing (log in with `claude` first); Slack alerts are forced into dry-run during evals. "Today" is pinned to the data snapshot, 2024-09-30 (`EVAL_AS_OF`): the latest event in the sample data is 2024-09-25, and at a later date every in-progress task would be years late.

### Run Project B — MCP Server

```bash
# Start MCP server (stdio mode) as the owner of an API key
MCP_API_KEY=cat_… uv run construction-mcp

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

**Setup:** Go to [api.slack.com/apps](https://api.slack.com/apps) → your app → add scopes `app_mentions:read` + `chat:write`, enable Socket Mode, subscribe to `app_mention` event. Then set your Slack member ID on your user in the web Permissions page. The bot needs `APP_API_URL` and `SLACK_BOT_SERVICE_TOKEN` (same value as the app service's).

### Run Tests

```bash
uv run python -m pytest tests/ -v     # Python: tools, AI service, MCP, Slack bot (against a fake gateway)
(cd web && npm test)                   # App service: policy, scoping, schedule maths
```

---

## Database

Two databases, one per service:

- **`construction_app`** (app service, Prisma Migrate: `web/api/prisma/`) — projects, tasks, task dependencies, defects, compliance records, users, project scope, API keys, audit events, with `CHECK` constraints for enums, progress 0–100, date order and no self-dependency.
- **`construction_ai`** (AI service, Alembic: `core_tools/migrations/`) — the reference data and regulation corpus described below.

The tools read project data through `core_tools.project_source`: from the app service's `/api/internal` (one snapshot per project, cached for the duration of one request or agent run), or from the bundled sample when `APP_API_URL` is unset. Reference data is read with parameterised SQLAlchemy Core queries.

| | |
|---|---|
| Backends | **PostgreSQL** (docker compose / production) · **SQLite** (zero-setup default, tests) — chosen by `DATABASE_URL` |
| Schema | `core_tools/schema.py`: 6 tables (3 reference + 3 regulation corpus) with `CHECK` constraints and query-path indexes |
| Migrations | Alembic (`core_tools/migrations/`); a test fails if `schema.py` and the migrations drift apart |
| Project data | owned by the app service; seeded there from `data/*.csv` + `task_dependencies.json` |
| Reference data | Rebuilt from public sources, reloaded on every `init`: `historical_delays.csv` (v2 benchmark), `duration_ratio_quantiles.csv` (both DSLIB), `climate_rain_days.csv` (Open-Meteo); v1 sample kept in `data/archive/` |

```bash
uv run construction-db init      # migrate to head; seed if empty (safe to run repeatedly)
uv run construction-db upgrade   # apply new migrations only
uv run construction-db reset     # drop, migrate, reseed
uv run construction-db current   # show applied revision

# Point the AI side at Postgres instead of SQLite
export DATABASE_URL=postgresql+psycopg://construction:construction@localhost:5433/construction_ai
```

### Delay benchmark (v2: DSLIB + local wet weather)

`historical_delays` is the benchmark behind the P90 rule in `core_tools.risk`
and the `get_history_delays` tool.

| Version | File | Content |
|---|---|---|
| v1 | `data/archive/historical_delays_v1_sample.csv` | Illustrative per-city/season figures. Not loaded. |
| **v2** | `data/historical_delays.csv` | Task-type benchmark from **DSLIB** (real projects), made local by a rain-day adjustment per city and month. |

No public Australian dataset has task-level planned vs actual durations
(public reporting, e.g. VAGO's major projects tables, stops at whole-project
dates). So v2 is a reference-class benchmark: real activity data from another
country, adjusted for local conditions, with both sources named in every
answer.

**Layer 1 — DSLIB**, the empirical project library of Ghent University's OR&S group:

> Batselier, J. & Vanhoucke, M. (2015). Construction and evaluation framework
> for a real-life project database. *International Journal of Project
> Management*, 33(3), 697–710. https://doi.org/10.1016/j.ijproman.2014.09.004

- **Scope:** construction projects whose tracking data is rated authentic
  (green) in that paper: 72 projects. 995 bookkeeping entries are dropped
  (planned under 2 working days, or actual/planned outside 0.1–10×), leaving
  3,445 finished activities, 76% mapped to a task type by Dutch/French/English
  keywords. A task type needs ≥ 20 activities from ≥ 5 projects; others
  (`survey`, `tunnelling`, unknown types) fall back to the pooled `all` row
  (`"pooled": true` in the tool result).
- **Measure: the task's own duration overrun** = max(0, actual − planned
  duration) in calendar days. Slip inherited from late predecessors is left
  out: whether it moves the project end is the CPM cascade rule's job. The
  rubric compares the same quantity for an in-progress task:
  `overrun_days_estimate` = projected − planned duration.
- **Per task type:** `delay_frequency_pct` = share that overran;
  `avg_delay_days` = mean overrun of those; `p90_delay_days` = 90th percentile
  overrun. (Column names predate v2.) No delay causes, city or season in DSLIB.
- **Full distribution** of actual/planned duration per task type (quantiles
  0, 5, …, 100) in `duration_ratio_quantiles`, for the forecast below.

**Layer 2 — wet weather by city and month** (`core_tools.climate`):

- Daily precipitation 1995–2024 from the Open-Meteo historical API (ERA5) for
  each project city and for Ghent; share of days with ≥ 1 mm (the BoM rain-day
  convention) per calendar month. Same source for every location, so
  differences are like-for-like.
- Adjustment = Σ over the task's working days of sensitivity × (P(rain day |
  city, month) − P(rain day | Ghent, month)). Ghent has ~144 rain days a year,
  more than any project city, so the adjustment is usually negative: a
  Brisbane excavation in August gets a lower P90 than in February.
- **Assumption, not data:** `WEATHER_SENSITIVITY` (share of a rain day lost:
  excavation 1.0 … facade 0.6 … fitout/MEP 0).

Switching v1 → v2 and adding the weather layer left every project and task
severity in the sample data unchanged (as-of 2024-07-15 and 2024-09-30).

Rebuild (download the [DSLIB release zip](https://github.com/MarioVanhoucke/DSLIB-Dynamic-Scheduling-Empirical-Project-Library/releases/latest) and unpack it):

```bash
uv run --with openpyxl import-dslib "path/to/DSLIB 3.4"
uv run import-climate
```

Only aggregates are committed. DSLIB has no licence file and asks to be
cited, so the raw activity data stays out of the repository.

### Project forecast (Monte Carlo)

`forecast_project(project_id, on_date=None)` (MCP, Slack; roles admin and pm)
answers "when will we finish, how sure are we, and what will we be doing on
day X?" (`core_tools.forecast`):

- 2,000 simulated schedules over the dependency network. Finished tasks keep
  their dates; every other task draws actual/planned from its task type's
  DSLIB distribution; in-progress tasks simulate only the remaining work;
  each window gets the city's rain-day adjustment.
- Returns project finish P10/P50/P80/P90, P(finish by the planned date), per
  task finish P50/P90 and criticality index (share of runs in which it drives
  the end date), and with `on_date` the chance each task is in progress or
  done that day. Fixed seed: same data, same answer.

**Backtest on real projects** (`core_tools.dslib_backtest`, results in
`evals/forecast_backtest.json`): 64 DSLIB projects whose tracking
ran to completion, replayed at the tracking periods nearest 25/50/75% of the
planned duration (189 snapshots), forecast with a duration
distribution that leaves the project itself out.

| | P10 | P50 | P80 | P90 | P50 error (median / mean, % of planned duration) | Brier P(on time) |
|---|---|---|---|---|---|---|
| Ideal coverage | 0.10 | 0.50 | 0.80 | 0.90 | | |
| **pace = history** (default) | 0.38 | 0.52 | 0.80 | 0.87 | 5.5 / 12.2 | 0.225 |
| pace = current | 0.40 | 0.56 | 0.81 | 0.89 | 5.6 / 13.8 | 0.229 |
| Planned finish | | | | | 8.4 / 14.9 | |
| Current velocity, no uncertainty (CPM forecast) | | | | | 4.9 / 12.5 | 0.28 (yes/no) |
| Always the base rate (62% late) | | | | | | 0.236 |

What this says:
- **The ranges are usable:** P80 and P90 cover the real finish about as often
  as they should. That is the forecast's job — "90% sure we finish by …".
- **The low end is not:** P10 covers ~40% instead of 10%. Many DSLIB
  activities are recorded exactly on plan, so the distribution has a lump at
  "as planned" and the low quantiles sit on it.
- **The midpoint is no sharper than simple extrapolation** (P50 error 5.5% vs
  4.9% for current velocity), and P(on time) beats the base rate only a
  little (Brier 0.225 vs 0.236) — it does clearly beat a yes/no answer (0.28).
- `pace = history` (remaining work goes like typical tasks) beat `current`
  (today's velocity plus noise) on Brier and mean error, so it is the default.

Relations are finish-to-start in the sample data; the backtest also uses
DSLIB's SS/FF/SF relations and lags.

```bash
uv run --with openpyxl python -m core_tools.dslib_backtest "path/to/DSLIB 3.4" --out evals/forecast_backtest.json
```

**Backtest of the alert rules** (`core_tools.rule_backtest`, results in
`evals/rule_backtest.json`). The hybrid agent's alert decision comes from the
rules, so this measures what the hybrid pipeline would really have told a
project manager. It uses the same 189 snapshots. Every in-progress activity is
graded by `risk.grade_schedule` with the production inputs: the progress gap
from `schedule.progress_metrics`, the P90 overrun for its type with the
project left out, and the cascade risk from two deterministic forecasts (the
task finishing at today's velocity vs on plan). The outcome is what really
happened: a project or task counts as late when it finished more than 10% of
its planned duration after the planned finish. DSLIB has no defect or
compliance records, so only the schedule rules are tested.

Will this project finish late? (189 snapshots, 40% were late)

| Alert when … | Alert rate | Precision | Recall | F1 |
|---|---|---|---|---|
| Schedule rules grade MEDIUM or above (before the forecast rule) | 11% | 55% | 15% | 0.23 |
| **Schedule rules or P(late) ≥ 50% (hybrid agent now)**, held-out projects | 31% | 67% | 52% | **0.59** |
| Monte Carlo forecast alone: P(late) ≥ 50% | 25% | 75% | 48% | 0.59 |
| Any in-progress task is 10%+ behind its expected progress | 25% | 49% | 31% | 0.38 |
| Today's velocity projects a late finish | 17% | 75% | 32% | 0.45 |
| Always | 100% | 40% | 100% | 0.57 |

What this found, and what changed:
- **The schedule rules were conservative and missed most late projects.**
  When they alerted they were right about half the time, but they caught 15%
  of the projects that finished late. On activities not yet due, a MEDIUM+
  grade was late 83% of the time (10 of 12), but most late activities were
  graded LOW.
- **The misses come from the cascade gate, and from not looking ahead.**
  Severity is LOW whenever the slip looks absorbed by float (183 activities,
  45% of them still late) or the task has no successors (52, 90% late). 14
  activities whose slip did move the project end were graded LOW because their
  progress gap was under 10%; all 14 finished late (the gap is measured from
  the task's own start, so a task that started late but runs at plan speed
  shows no gap). And the rules grade only tasks already under way: risk in
  tasks not started yet (an overrun-prone task type, a rainy season, no float)
  is invisible to them.
- **So the forecast became a rule.** `risk.assess_project` now adds a
  `forecast` finding: MEDIUM when the Monte Carlo P(finishing more than 10% of
  the planned duration late) is at least 50%, HIGH at 70%. The finding names
  the unfinished tasks that most often drive the end date (criticality index),
  and the ReAct investigation is told to explain why those tasks threaten it.
  The schedule, defect and compliance rules are unchanged.
- **Thresholds were not tuned on the scores they are reported with.** 50% is
  fixed ("late in most simulated schedules"). 70% was chosen by grouped
  5-fold cross-validation (projects never split across folds, as the lowest
  cut-off with at least 85% precision on the training folds); on the held-out
  folds HIGH alerts were right 80% of the time, short of that 85% target.
  Tuning the MEDIUM cut-off for F1 instead would alert on half of all
  snapshots at 49% precision, barely better than always alerting, so it was
  not used.
- **Forecast alone is as good as rules plus forecast** (F1 0.59 both; the
  schedule rules add 3 late projects and 7 false alarms). The schedule rules
  stay because they say which task is behind and by how much, which the
  explanation and the investigation use.
- On the 10 sample projects the forecast rule fires once (PRJ-001, MEDIUM,
  already HIGH from other rules), so no sample project's severity changed.
- The 20-scenario eval below could not show any of this, because it compares
  the rules with AI-written labels, not with outcomes.

Limits: Belgian building projects only, tracking data in weekly to monthly
periods, the backtest's cascade risk is computed from forecasts rather than
from CPM float, the backtest forecast runs 300 simulations without weather
(production: 2,000 with the city's rain days), and 64 projects is a small
sample: the held-out numbers would move by several points with another split.

```bash
uv run --with openpyxl python -m core_tools.rule_backtest "path/to/DSLIB 3.4" --out evals/rule_backtest.json
```

Containers run `construction-db init` on start; on PostgreSQL it holds an advisory lock, so several services starting together don't race each other's migrations.

Run the test suite against Postgres with `TEST_DATABASE_URL=… uv run python -m pytest` (default: a temporary SQLite file).

---

## Regulation RAG (WHS Regulations 2011)

`search_regulations` answers questions from the text of the **Work Health and Safety
Regulations 2011 (Cth)** — the model regulations the states' WHS regulations follow
(NSW, Qld, WA, SA, Tas, ACT, NT; Victoria has its own OHS regulations). Every project
in the sample data carries WHS obligations, and its defects (asbestos in a slab,
groundwater in an excavation, an unmapped water main) are WHS topics.

```
legislation.gov.au Word compilation (CC BY 4.0)
  → parse by drafting style: Chapter > Part > Division > regulation   (parse_legislation.py)
  → chunk: one regulation per chunk; long ones split at subregulations, then paragraphs;
           each chunk prefixed "WHS Regs 2011 R291 heading / Chapter > Part"
  → data/regulations/WHSR2011.csv (558 regulations → 634 chunks, committed with attribution)
  → PostgreSQL: pgvector + GIN full-text  |  SQLite: FTS5 + numpy
  → bge-m3 embeddings via local Ollama (corpus and questions never leave the machine)

question → "regulation 291" in the text? exact match first
         → rewrite: local qwen2.5:7b restates site language as regulatory terms
           ("jackhammering … their hearing" → "noise exposure; audiometric testing")
         → vector search on question + terms (cosine)
         → refuse if the ORIGINAL question's best similarity < 0.517 → top k clauses
         → optional: cross-encoder rerank of the top 20 (bge-reranker-v2-m3)
         → keyword search only as a fallback when vectors are unavailable
```

**Every stage was kept or dropped by the dev split.**
- **Keyword fusion: dropped.** Weighted Reciprocal Rank Fusion is implemented, but every
  keyword weight above 0 lowered dev Hit@1 (65% → 47% at equal weight). Legal text repeats the
  same duty vocabulary ("a person conducting a business or undertaking must ensure…") in hundreds
  of regulations, so term overlap ranks poorly.
- **Query rewriting: kept** (dev Hit@1 65% → 78%). A failure analysis found most misses were site
  slang ("leads" retrieved the *lead* regulations) or a neighbouring duty. Refusal is still judged
  on the original question, so a rewrite cannot dress an off-topic question up as in scope.
- **Reranking: optional.** Adding the cross-encoder tied rewriting on dev (Hit@1 80% vs 78%, MRR
  0.859 vs 0.868) at ~6× the latency. It scores higher on test (88% Hit@1), but choosing it for
  that would be tuning on the test set.

**Eval** (`evals/rag/`, full table in [`evals/RAG_COMPARISON.md`](evals/RAG_COMPARISON.md)):
122 questions, split 50/50 into dev and test within each type. Thresholds, weights and stages
were chosen on dev; the numbers below are test.

| Type | Count | How it was made |
|---|---|---|
| Keyword-style | 30 | Generated by an LLM from sampled regulations |
| Paraphrase | 30 | Generated by an LLM; rejected automatically if it reuses the regulation's heading words |
| "Regulation N" | 12 | Templates naming a regulation number |
| Site scenarios | 30 | Many from this project's own defects; written and labelled by Claude against the regulation text, not yet reviewed by a person |
| Out of scope | 20 | Construction questions the regulations don't cover (building code, tax, planning, contracts) |

| Test split (51 in-scope, 10 out-of-scope) | Hit@1 | Hit@5 | MRR@10 | p50 latency | Out-of-scope refused | In-scope wrongly refused |
|---|---|---|---|---|---|---|
| Keyword only (Postgres full-text) | 27% | 49% | 0.381 | 0.07 s | — | — |
| Hybrid, equal-weight RRF (bge-m3) | 55% | 84% | 0.667 | 0.2 s | 100% | 2% |
| bge-m3 vectors + exact numbers | 76% | 88% | 0.817 | 0.1 s | 100% | 2% |
| **+ query rewriting (recommended)** | **82%** | **94%** | **0.874** | **1.1 s** | **100%** | **2%** |
| + rewriting + rerank (optional) | 88% | 96% | 0.921 | 6.9 s | 100% | 2% |

**Adjudication.** After the first run, every config's test misses were read against the
regulation text. Five questions gained a second accepted regulation; for example, the same duty
appears word for word in the lead and asbestos chapters. Before adjudication the vector config
scored 69% Hit@1 and 86% Hit@5. Strict scores are in the full report, and the analysis is in
[`evals/rag/FAILURES.md`](evals/rag/FAILURES.md).

**Limits.**
- The test split is small: one question is worth about 2 points.
- Generated questions have one gold regulation although another may also answer them, so their
  hit rates are a lower bound.
- The adjudicated labels and the rewrite prompt's examples were written after seeing failures.
- The eval measures retrieval only, not the final answer an LLM writes from it.
- At 634 vectors PostgreSQL uses an exact scan, which is faster than the per-model partial HNSW
  index at this size and has 100% recall. The index takes over as the corpus grows.

**Grounding.** The ReAct root-cause step can search regulations; a cited clause_id counts only
if a search in that loop returned it, and a cause citing nothing but regulations is dropped —
the law explains a requirement, it is never by itself why a task is late.

**Regression check on the 20 delay cases** (hybrid mode, same judge, before vs after adding
`search_regulations`):
- **Severity, alert decisions and judge scores:** identical for Claude Sonnet and qwen2.5:7b.
- **Sonnet:** investigations with a grounded root cause rose from 91% to 100%. It cites R466 (the
  5-day notice to the regulator before asbestos removal) beside defect D001. p50 latency went from
  18.9 s to 21.9 s.
- **qwen2.5:7b:** cites no clauses, so the tool costs it about 9 s p50 and gives it nothing.
- **What the first run exposed:** the 7B model copied the "asbestos" example from the prompt into
  every search, including tunnel projects, and two tunnel cases ran out of the 8-round budget.
- **Fix:** queries now use the retrieved item's own description, and the budget is 10 rounds. The
  Sonnet run above used the old 8-round budget and never reached it.

```bash
uv run import-regulations parse data/raw/whs-regulations-2011-C29.docx --doc WHSR2011
uv run import-regulations load                 # CSV → database
uv run import-regulations embed --model bge-m3 # needs `ollama pull bge-m3`
export REGULATION_REWRITE_MODEL=ollama:qwen2.5:7b                 # query rewriting (recommended)
# uv sync --all-packages --extra rerank && export REGULATION_RERANK_MODEL=BAAI/bge-reranker-v2-m3
uv run import-regulations search "asbestos found in the slab, who can remove it?"
DATABASE_URL=postgresql+psycopg://… uv run python evals/rag/run_rag_eval.py
```

Source: Work Health and Safety Regulations 2011, compilation No. 29 (F2026C01261), downloaded
from the Federal Register of Legislation on 14 December 2026 (www.legislation.gov.au, CC BY 4.0);
content has been split into clauses. The NCC 2022 parser (`parse.py`) is kept for local use only:
the NCC's licence is CC BY-ND, so its clauses are never committed.

---

## Run in Docker

```bash
docker compose up -d --build                  # db, api, ai-service, web client, MCP server
docker compose --profile slack up -d --build  # + Slack bot (needs SLACK_* / ANTHROPIC_API_KEY in .env)
```

Open http://localhost:8080 for the web app (local demo login lists the seeded users). The Postgres volume's first start creates both databases; if you have a `pgdata` volume from before the split, create the second one yourself (`CREATE DATABASE construction_ai`) or `docker compose down -v` to start fresh.

| Service | Port | Dockerfile | Owns | Key env |
|---------|------|-----------|------|---------|
| `api` | 3001 | `web/api/Dockerfile` | `construction_app` | `DATABASE_URL`, `JWT_SECRET`, `AI_SERVICE_URL`, the three tokens |
| `ai-service` | 8100 | `packages/ai-service/Dockerfile` | `construction_ai` | `DATABASE_URL`, `APP_API_URL`, `INTERNAL_API_TOKEN`, `AI_SERVICE_TOKEN` |
| `client` | 8080 | `web/client/Dockerfile` | — | nginx, proxies `/api` to `api` |
| `mcp-server` | 8000 | `packages/mcp-server/Dockerfile` | — | `APP_API_URL`, `PORT`, `MCP_PUBLIC_URL` |
| `slack-bot` | — | `packages/slack-bot/Dockerfile` | — | `APP_API_URL`, `SLACK_BOT_SERVICE_TOKEN`, `SLACK_*`, model keys |

The compose file has local-only defaults for `INTERNAL_API_TOKEN`, `AI_SERVICE_TOKEN`, `SLACK_BOT_SERVICE_TOKEN` and `JWT_SECRET`; set real values in `.env` anywhere else.

MCP clients connect to `http://<host>:8000/mcp` with header `Authorization: Bearer <api key>`, e.g. Claude Code:

```bash
claude mcp add --transport http construction http://localhost:8000/mcp --header "Authorization: Bearer cat_…"
```

---

## Claude Desktop / Claude Code Integration (Local)

Claude can launch the MCP server over stdio on your machine, so there is no MCP
server to host and no public URL. It still needs the app service running (it holds
the data and decides access) and an API key to act with. (Claude.ai on the web can
only reach a public HTTPS endpoint — see Deployment.)

Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "construction": {
      "command": "/absolute/path/to/uv",
      "args": [
        "--directory", "/absolute/path/to/construction-ai-toolkit",
        "run", "--package", "construction-mcp-server", "construction-mcp"
      ],
      "env": { "MCP_API_KEY": "cat_…", "APP_API_URL": "http://localhost:3001" }
    }
  }
}
```

- `command`: use the full path from `which uv` — Claude Desktop does not inherit your shell's `PATH`.
- `MCP_API_KEY`: whose permissions the session has — issue a key on the web Permissions page. An admin's key sees every project; `sarah.chen` (pm) only PRJ-001. Without it every call is denied.
- `APP_API_URL`: the app service. "Today" (`AS_OF_DATE`) and query rewriting (`REGULATION_REWRITE_MODEL`) are now set on the app and AI services, not here.

Restart Claude Desktop → the tools that user's role allows appear in the tool menu.

Claude Code (registered for this project only):

```bash
claude mcp add -s local construction -e MCP_API_KEY=cat_… -e APP_API_URL=http://localhost:3001 -- "$(which uv)" --directory "$PWD" run --package construction-mcp-server construction-mcp
```

**Example prompts after connecting:**

- `@project://PRJ-001 What are the biggest risks on this project today?`
- Select `/risk_assessment_template` → enter PRJ-003 → full risk report
- Select `/daily_report_template` → enter PRJ-005 → client-ready daily report
- `PRJ-008 会不会延期？按期完成的概率是多少？` → calls `forecast_project`

---

## Eval Results

These scenarios test the agent's behaviour: which tools it calls, whether it
grounds its claims, whether the alert goes out. They are not a test of
whether the risk call is right. The 20 labels were written by an AI, and four
were revised after the rules changed, so agreement with
them is not accuracy. For accuracy against what really happened, see the rule
backtest under Project forecast.

20 labelled scenarios across the 10 projects, evaluated at the data snapshot
(2024-09-30) against the v2 delay benchmark (DSLIB + wet-weather adjustment).
The 3B/7B models run locally via Ollama; Sonnet (as agent and as judge) runs
through the local `claude` CLI on a Claude subscription
(`claude-cli:sonnet`), so the whole run costs $0 in API fees. Regenerate with `uv run python evals/compare.py`; the full table
is in `evals/COMPARISON.md`.

| | Autonomous 3B | Autonomous 7B | Autonomous Sonnet* | Hybrid 3B | Hybrid 7B | Hybrid Sonnet* | Rules only |
|---|---|---|---|---|---|---|---|
| Alert decision accuracy | 45% | 17% | 75% | **80%** | **80%** | **80%** | 80% |
| Severity exact | 25% | 11% | 50% | **60%** | **60%** | **60%** | 60% |
| Severity within ±1 | 50% | 39% | 90% | **100%** | **100%** | **100%** | 100% |
| Judge: correctness (±1 level) | 35% | 89% | 90% | **100%** | **100%** | **100%** | 100% |
| Judge: specificity | 85% | 100% | 100% | **100%** | **100%** | **100%** | 100% |
| Judge: actionability | 0% | 72% | 100% | **100%** | **100%** | **100%** | 70% |
| Avg tool calls / case | 1.8 | 7.3 | 9.8 | 1.8 | 2.9 | 3.2 | 0 |
| Runs that errored (iteration cap) | 0 | 2 | 0 | 0 | 0 | 0 | 0 |
| Invalid tool-call rate | 0% | 0% | 0% | 0% | 0% | 0% | 0% |
| ReAct investigations with a grounded root cause | — | — | — | 64% | 100% | 91% | — |
| Root causes kept / dropped by grounding | — | — | — | 18 / 4 | 26 / 0 | 38 / 0 | — |
| Latency p50 | 26 s | 126 s | 41 s | 22 s | 79 s | 19 s | 0.2 s |

All runs use the same "today": `AS_OF_DATE=2024-09-30` drives every tool, and
the autonomous agent's system prompt states `TODAY: 2024-09-30` (the Slack bot's
prompt does the same), so no model falls back to the real date. The autonomous
agent has the same eight data sources as the rules: schedule, progress gap,
dependencies, weather, history, defects, compliance, plus the alert tool.

\* Sonnet runs through the local `claude` CLI (`--model claude-cli:sonnet`), which
cannot hand tool calls back to a caller, so tool use is emulated in text: the
tool schemas go into the prompt and `<tool_call>{...}</tool_call>` blocks in the
reply are parsed and executed by the same loop as the other models. Native API
tool use may score differently.

How to read this:

- **Autonomous → hybrid** is the architecture change. When the LLM decides
  severity and whether to alert, the small models fail in two different ways.
  3B stops after one or two calls (it never opens defects or compliance) and
  grades most projects LOW. 7B does the opposite: it calls 7–8 tools and writes
  a correct analysis (judge correctness 89%), then ends with a text report and
  never calls `send_slack_alert`, so it alerts on 0 of 18 completed runs. Adding
  the defect and compliance tools lengthened the workflow, and that cost 7B its
  final step (56% → 17%). With the decision moved into code, alert accuracy is
  80% on the same models.
- **A stronger model gets close to the rules but is still less reliable.** Given
  the same data sources, Sonnet's alert decisions match the rules on 19 of 20
  cases (75% vs 80%, up from 50% before it had defect and compliance tools), and
  it misses the same four ambiguous labels the rules miss. The 20th case (E012)
  shows the risk of letting the model decide: Sonnet called three tools,
  graded the project MEDIUM, then wrote that the Slack webhook was not configured
  and described a Sydney weather forecast it had never fetched. No alert was
  sent. Code that always sends cannot do this.
- **The hybrid columns have identical accuracy by design.** The rules
  decide, so the model only affects the root-cause investigation and the
  explanation. The judge shows what the model adds: rules-only explanations are
  correct and specific but only 70% actionable; the LLM explanations reach 100%.
- **v1 → v2 benchmark did not change a single decision.** Every task's severity
  is identical under the v1 sample benchmark and the v2 DSLIB benchmark, so the
  rules-only and hybrid accuracy rows are unchanged (80% / 60% / 100%).
- **Tool design matters more than the data for small models.** The first v2
  version of `get_history_delays` asked the model for task type, city, start
  date and duration. qwen2.5:7b invented them (`start: 2024-01-01`,
  `duration_days: 365`, `city: "CityName"`, task names instead of types) or
  passed an unsupported `project_id`; four investigations hit the iteration cap
  and the grounded rate fell from 100% to 45%. Even the "successful" calls
  returned a different P90 from the one the rules used. v1 had the same flaw
  with fewer arguments: calls like `task_type: "Concrete Piling"` silently got
  "no data". The tool now takes only `task_id` and derives the rest from the
  task record, so it returns exactly the P90 the rules grade with (a test checks
  this). Invalid calls went to 0% and no investigation hits the cap.
- **Grounding catches citations, not numbers.** In the latest run (after the
  forecast rule was added) 3B's four dropped causes cite tool or field names
  (`analyze_progress_gap`, `non_compliant_items`) instead of record IDs, on
  PRJ-002; Sonnet answered one investigation (PRJ-003) from the findings
  without calling a tool, which the loop rejects. In the run before, 7B twice
  cited D001 for PRJ-009, which has no defects (D001 belongs to PRJ-001); this
  run it did not. These numbers move between runs, and test cases that share a
  project and date repeat the same mistake, so read them as a range. An earlier
  version of the check was too strict: it accepted an ID only if a tool in the
  loop had returned it, so causes citing D001, D007, D014 or D015 straight from
  the rules' findings were dropped although they were the labelled causes, as
  were causes that listed the project ID next to real evidence. IDs in the
  findings the agent is given now count as seen (code retrieved those records),
  and the project ID is stripped rather than fatal. A wrong figure attached to a
  real ID (e.g. "slips 145 days" for a task that is 145 days *ahead*) is not
  caught. That is the next check to add.
- **The forecast finding reaches the explanation and the investigation.** On
  PRJ-001 the forecast names T008 (interior fit-out, not started) as a driver of
  the end date. The explanation guard requires every driver to be cited, so 3B's
  first draft was sent back once for leaving out T008; Sonnet and 7B cited it
  first time and their investigations include a cause on T008. 7B's cause is
  shallow ("high probability of delay and lack of start"): naming the task is
  easy, explaining why it is risky needs the history and dependency checks the
  prompt asks for.
- **The strong model adds most in the bounded role.** In the hybrid pipeline
  Sonnet proposes more grounded root causes than the small models (38 vs
  18–26), none dropped, at 19 s per project. In the autonomous role the same
  model missed an alert and invented a weather check.
- **80% is the ceiling of this label set, not of the rules.** Two pairs of cases
  label the same project and date both "alert" and "don't alert", so no system
  can score above 90%. The other two misses are PRJ-005, which the rules grade
  MEDIUM (gap 22%, own overrun forecast 147 days vs a weather-adjusted P90 of 0) and the label
  grades LOW. Severity is never more than one level off.

---

## Key Design Decisions

**Why is grading a workflow and root-cause analysis an agent?**
Grading has a fixed procedure and a fixed rubric, so it runs as code: reproducible, unit-tested, and it can't forget to alert. Root-cause analysis has no fixed path (what to check next depends on the last result), so it is a ReAct loop over single-purpose read-only tools, constrained by grounding checks.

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
web/api/src/
├── domain/policy.ts   # Permission catalogue, crew-safety rules, role/user validation, scope checks
├── auth/              # Guard (JWT / API key / Slack service / internal token), users, keys
├── ai/                # Tool gateway (/api/tools) and AI service client
├── internal/          # /api/internal — project data for the AI service
├── projects/ tasks/ users/ audit/
web/api/prisma/        # schema.prisma, migrations/, seed.ts

packages/core-tools/src/core_tools/
├── registry.py        # Tool name → function (what the AI service exposes)
├── project_source.py  # Project data: app service /api/internal, or the bundled sample
├── app_client.py      # Client for the app service's tool gateway (Slack bot, MCP server)
├── db.py              # Engine from DATABASE_URL (Postgres / SQLite) — AI database
├── schema.py          # Reference + regulation tables, CHECK constraints, indexes
├── migrations/        # Alembic env + versions/
├── data_layer.py      # Project reads (via project_source) + reference SQL → plain dicts
├── llm.py             # Provider layer (Claude / Ollama), tool-call validation, shared tool-use loop
├── seed.py            # Load reference data (benchmarks, climate, quantiles)
├── dbcli.py           # construction-db CLI (init / upgrade / seed / reset)
├── dependencies.py    # get_task_dependencies (cascade risk)
├── schedule.py        # get_schedule_data, analyze_progress_gap
├── weather.py         # check_weather_impact (Open-Meteo)
├── history.py         # get_history_delays
├── compliance.py      # check_compliance, lookup_regulation (regulation register, no project data)
├── defects.py         # find_by_type, get_all_for_project
└── regulations/       # RAG: parse_legislation / chunk / embed / store / rewrite / rerank / search / cli

packages/ai-service/src/ai_service/
└── app.py             # FastAPI: POST /tools/{name}, POST /insights/{id}, service-token auth

packages/delay-agent/src/delay_agent/
├── agent.py           # Main tool-use loop with iteration safeguard
├── prompts.py         # System prompt
├── notifier.py        # Slack webhook sender
├── scheduler.py       # APScheduler daily runner
└── config.py          # .env loader

packages/mcp-server/src/construction_mcp/
├── server.py          # SecureFastMCP: key auth via app service, per-user tool list, tools → gateway
├── resources.py       # Markdown renderers for project://, schedule://, compliance://, regulation://
└── prompts.py         # daily_report, risk_assessment templates

packages/slack-bot/src/slack_bot/
├── bot.py             # Slack App entry point (Socket Mode)
├── handler.py         # Claude API agentic loop
├── dispatcher.py      # Tool execution via the app service's gateway
├── tool_defs.py       # Anthropic tool schemas + role filter
├── roles.py           # Slack user ID → app service identity
└── config.py          # .env loader
```
