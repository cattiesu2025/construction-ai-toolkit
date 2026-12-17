# Site Control — web app

A full-stack web surface for the Construction AI Toolkit: the fourth surface
next to the delay agent, the MCP server and the Slack bot. It makes the data
the agents reason about visible and editable:

| Page | What it shows / does |
|------|----------------------|
| **Portfolio** | Duration-weighted planned vs actual progress per project, overdue critical-path tasks, open critical defects, non-compliant items |
| **Project → Timeline** | Gantt: planned window filled by % complete, actual start→finish, critical path, the as-of date |
| **Project → Workflow** | Task dependency graph (auto-laid-out DAG). Drag between tasks to add a dependency, click an arrow to remove it; cycles are rejected |
| **Project → Tasks** | Task table; click any task to edit plan or progress |
| **Project → Defects & compliance** | Defects by severity, compliance status (hidden from workers, as on the agent surfaces) |
| **Permissions** | Users, roles, project scope and crew — edits `config/users.json` — plus the role × permission matrix |
| **Audit log** | Every allow/deny decision from web, Slack and MCP, in one place |

## Stack

- **Frontend:** React 19 + TypeScript, Vite, Tailwind CSS v4, TanStack Query, React Router, React Flow + dagre (workflow graph), Recharts
- **Backend:** NestJS 11 + TypeScript, Prisma 6, class-validator, JWT
- **Database:** the same PostgreSQL as the Python packages

## How it fits the rest of the repo

```
             config/users.json  ◄── one user/role/scope file
               ▲     ▲     ▲
   Slack bot ──┘     │     └── web (NestJS)  ◄── React client
   MCP server ───────┘           │
        │                        │
        └──── PostgreSQL ◄───────┘      logs/audit.jsonl ◄── all surfaces
```

- **One schema owner.** Alembic (Python) owns the schema. Prisma is a read model
  produced by `prisma db pull` with camelCase renames; `prisma migrate` is never run.
- **One permission file.** The web reads and writes `config/users.json`
  atomically; the Python `UserDirectory` reloads it on change, so a role change
  made on the Permissions page applies to Slack and MCP immediately.
  Validation rules match `core_tools.authz._parse_user` (only admins get `*`,
  workers need a crew).
- **Permissions checked per request.** The JWT carries only the user id; role
  and scope are re-read on every request, so disabling a user or narrowing
  their projects takes effect at once, not when the token expires.
- **One audit trail.** Mutations, denials and logins are appended to
  `logs/audit.jsonl` in the `core_tools.audit` format with `surface: "web"`.

### Web permissions

| Action | admin | pm | worker |
|--------|:-----:|:--:|:------:|
| View projects in scope | ✓ | ✓ | ✓ (own crew's tasks only) |
| Update progress (actual dates, %, notes) | ✓ | ✓ | ✓ (own crew only) |
| Create / edit / delete tasks and dependencies | ✓ | ✓ (own projects) | — |
| Manage users and roles | ✓ | — | — |
| Read the audit log | ✓ | — | — |

Out-of-scope tasks return 404, so the API does not reveal which ids exist.

## Run it locally

```bash
docker compose up -d db
DATABASE_URL=postgresql+psycopg://construction:construction@localhost:5433/construction uv run construction-db init
```

```bash
cd web
npm install
cp api/.env.example api/.env    # set JWT_SECRET
npx --workspace api prisma generate
npm run dev                      # API on :3001, client on http://localhost:5173
```

With `WEB_DEV_LOGIN=true` the login page lists the users from `config/users.json`
for one-click demo sign-in. Without it, sign in with a user id and an API key
from `uv run construction-mcp-keygen <user-id>`.

```bash
npm test                         # API unit tests (policy, schedule maths, cycle check)
```

## Layout

```
web/
├── api/                     NestJS
│   ├── prisma/schema.prisma  read model of the Alembic schema
│   ├── src/domain/           pure logic: policy.ts, schedule.ts (unit-tested)
│   ├── src/auth/             JWT guard, users.json directory, access checks
│   ├── src/projects/         portfolio + project detail
│   ├── src/tasks/            tasks + dependencies (cycle check)
│   ├── src/users/            permissions + audit log
│   └── test/
└── client/                  React + Vite
    └── src/{pages,components,lib}
```
