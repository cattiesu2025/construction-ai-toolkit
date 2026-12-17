# Site Control — app service and web app

`web/api` is the **app service**: it owns the project and permission data and is
the one place access is decided, for this web app, the Slack bot and the MCP
server. `web/client` is the web app on top of it.

| Page | What it shows / does |
|------|----------------------|
| **Portfolio** | Duration-weighted planned vs actual progress per project, overdue critical-path tasks, open critical defects, non-compliant items |
| **Project → Timeline** | Gantt: planned window filled by % complete, actual start→finish, critical path, the as-of date |
| **Project → Workflow** | Task dependency graph (auto-laid-out DAG). Drag between tasks to add a dependency, click an arrow to remove it; cycles are rejected |
| **Project → Tasks** | Task table; click any task to edit plan or progress |
| **Project → Defects & compliance** | Defects by severity, compliance status (hidden from workers, as on the agent surfaces) |
| **Project → AI forecast** | Risk assessment and Monte Carlo finish forecast (P50/P80/P90, chance of finishing late, the tasks driving it), computed by the AI service |
| **Permissions** | Users, roles, project scope, crew, Slack link, API keys (issue / revoke), plus the role × permission matrix |
| **Audit log** | Every allow/deny decision from web, Slack, MCP and API callers |

## Stack

- **Frontend:** React 19 + TypeScript, Vite, Tailwind CSS v4, TanStack Query, React Router, React Flow + dagre (workflow graph), Recharts
- **Backend:** NestJS 11 + TypeScript, Prisma 6 (schema, migrations, seed), class-validator, JWT
- **Database:** PostgreSQL `construction_app`, owned by this service alone

## How it fits the rest of the repo

```
 React client ─JWT─┐   Slack bot ─service token─┐   MCP server ─API key─┐
                   ▼                            ▼                       ▼
 ┌──────────────── web/api (NestJS) ─────────────────────────────────────────┐
 │ auth guard → policy.ts → controllers / tool gateway → audit_events      │
 └────┬─────────────────────────────────────────────┬────────────────────┘
      ▼                                             │ /api/tools/:name, /insights
 construction_app (Prisma)                          ▼
                                   AI service (FastAPI) ──/api/internal──► back here
                                        └─► construction_ai (Alembic)
```

- **Database per service.** Prisma Migrate owns `construction_app`
  (`prisma/migrations/`, with hand-written `CHECK` constraints appended);
  the AI service's Alembic owns `construction_ai`. Neither touches the other's
  tables: the AI service reads projects from `/api/internal`.
- **One place for access control.** Roles are data (`roles`,
  `role_permissions`), edited on the Permissions page and checked on every
  request; `src/domain/policy.ts` defines what each permission means, which are
  unsafe for crew-scoped roles, and the scope rules. Every agent tool call — from the
  Slack bot or an MCP client — comes through `POST /api/tools/:name`:
  authorize → forward to the AI service → filter the result to the caller's
  scope → audit.
- **Callers the guard accepts:** a web JWT; a personal API key (`cat_…`,
  SHA-256 at rest, revocable); the Slack bot's service token with
  `X-On-Behalf-Of: slack:<member id>`; and the AI service's internal token,
  which only opens `@Internal()` routes. Principals are re-read from the
  database on every request, so disabling a user, revoking a key or narrowing
  their projects takes effect at once.
- **One audit trail.** Every decision is a row in `audit_events`.

### Roles

Admins add roles, tick permissions in the role × permission matrix and save;
every change is audited (`roles.create`, `roles.update` with what was granted
and revoked, `roles.delete`). Guards: the built-in `admin` role always has every
permission; you cannot remove `users.manage` from your own role or move
yourself to a role without it; a role still assigned to users cannot be
deleted; a role cannot become crew-scoped while its users have no crew.

Default web permissions:

| Action | admin | pm | worker |
|--------|:-----:|:--:|:------:|
| View projects in scope | ✓ | ✓ | ✓ (own crew's tasks only) |
| Update progress (actual dates, %, notes) | ✓ | ✓ | ✓ (own crew only) |
| Create / edit / delete tasks and dependencies | ✓ | ✓ (own projects) | — |
| See defects and compliance | ✓ | ✓ (own projects) | — |
| See AI risk and forecast | ✓ | ✓ (own projects) | — |
| Manage users, roles and API keys | ✓ | — | — |
| Read the audit log | ✓ | — | — |

Out-of-scope tasks return 404, so the API does not reveal which ids exist.

## Run it locally

```bash
docker compose up -d db                       # from the repo root
cd web
npm install
cp api/.env.example api/.env                  # set JWT_SECRET and the three tokens
npm run prisma:migrate --workspace api        # create construction_app's tables
npm run prisma:seed --workspace api           # sample projects + config/users.json
npm run dev                                   # API on :3001, client on http://localhost:5173
```

The AI forecast tab and agent tools need the AI service too (repo root):

```bash
uv run construction-db init && uv run construction-ai-service   # :8100, see ../.env.example
```

With `WEB_DEV_LOGIN=true` the login page lists the seeded users for one-click
demo sign-in. Otherwise sign in with a personal API key, issued on the
Permissions page or with:

```bash
npm run keygen --workspace api -- <user-id>
```

```bash
npm test                         # API unit tests (validation, policy, scoping, schedule maths)
```

## Layout

```
web/
├── api/                     NestJS app service
│   ├── prisma/               schema.prisma, migrations/, seed.ts
│   ├── src/domain/           pure logic: policy.ts, schedule.ts (unit-tested)
│   ├── src/auth/             guard, users + API keys, access checks, login
│   ├── src/ai/               tool gateway + AI service client
│   ├── src/internal/         read-only project data for the AI service
│   ├── src/projects/         portfolio, project detail, insights
│   ├── src/tasks/            tasks + dependencies (cycle check)
│   ├── src/users/            users, API keys, audit log
│   ├── src/cli/keygen.ts
│   └── test/
└── client/                  React + Vite (nginx in Docker)
    └── src/{pages,components,lib}
```
