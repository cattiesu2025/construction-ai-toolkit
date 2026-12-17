-- Roles become data: a roles table plus the permissions each role grants.
-- Existing users keep their role (the enum value becomes a foreign key).

CREATE TABLE "roles" (
    "id" VARCHAR(32) NOT NULL,
    "name" VARCHAR(100) NOT NULL,
    "description" TEXT NOT NULL DEFAULT '',
    "crew_scoped" BOOLEAN NOT NULL DEFAULT false,
    "all_projects_allowed" BOOLEAN NOT NULL DEFAULT false,
    "system" BOOLEAN NOT NULL DEFAULT false,
    "created_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "roles_pkey" PRIMARY KEY ("id"),
    CONSTRAINT "roles_id_slug" CHECK ("id" ~ '^[a-z][a-z0-9_]{1,31}$'),
    -- a crew-scoped role cannot also span every project
    CONSTRAINT "roles_crew_scoped_not_all_projects" CHECK (NOT ("crew_scoped" AND "all_projects_allowed"))
);

CREATE TABLE "role_permissions" (
    "role_id" VARCHAR(32) NOT NULL,
    "permission" VARCHAR(64) NOT NULL,

    CONSTRAINT "role_permissions_pkey" PRIMARY KEY ("role_id","permission")
);

ALTER TABLE "role_permissions" ADD CONSTRAINT "role_permissions_role_id_fkey"
    FOREIGN KEY ("role_id") REFERENCES "roles"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- The three roles that used to be hard-coded, with the same permissions.
-- admin is the system role: the policy grants it every permission, so it needs no rows.
INSERT INTO "roles" ("id", "name", "description", "crew_scoped", "all_projects_allowed", "system") VALUES
    ('admin',  'Admin',           'Full access, including users, roles and the audit log', false, true,  true),
    ('pm',     'Project manager', 'Runs assigned projects: schedule, defects, compliance, forecasts', false, false, false),
    ('worker', 'Worker',          'Sees and updates own crew''s tasks; regulation lookup', true,  false, false);

INSERT INTO "role_permissions" ("role_id", "permission") VALUES
    ('pm', 'project.view'), ('pm', 'project.insights'), ('pm', 'project.risk'),
    ('pm', 'task.progress'), ('pm', 'task.edit'),
    ('pm', 'list_projects'), ('pm', 'get_schedule_data'), ('pm', 'analyze_progress_gap'),
    ('pm', 'get_all_defects'), ('pm', 'find_defects_by_type'), ('pm', 'check_compliance'),
    ('pm', 'lookup_regulation'), ('pm', 'forecast_project'),
    ('pm', 'search_regulations'), ('pm', 'get_regulation_clause'),
    ('worker', 'project.view'), ('worker', 'task.progress'),
    ('worker', 'list_projects'), ('worker', 'get_schedule_data'), ('worker', 'analyze_progress_gap'),
    ('worker', 'search_regulations'), ('worker', 'get_regulation_clause');

-- Rules that named roles now depend on role settings, checked by the app
-- service (validateUser) since a CHECK cannot read another table.
ALTER TABLE "users" DROP CONSTRAINT "users_all_projects_admin_only";
ALTER TABLE "users" DROP CONSTRAINT "users_worker_has_crew";

ALTER TABLE "users" ALTER COLUMN "role" SET DATA TYPE VARCHAR(32) USING "role"::text;
ALTER TABLE "users" ADD CONSTRAINT "users_role_fkey"
    FOREIGN KEY ("role") REFERENCES "roles"("id") ON DELETE RESTRICT ON UPDATE CASCADE;
CREATE INDEX "users_role_idx" ON "users"("role");

DROP TYPE "Role";

ALTER TABLE "audit_events" ALTER COLUMN "role" SET DATA TYPE VARCHAR(32);
