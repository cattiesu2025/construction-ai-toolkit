-- CreateEnum
CREATE TYPE "Role" AS ENUM ('admin', 'pm', 'worker');

-- CreateTable
CREATE TABLE "projects" (
    "project_id" VARCHAR(20) NOT NULL,
    "project_name" VARCHAR(200) NOT NULL,
    "client" VARCHAR(200) NOT NULL,
    "location" VARCHAR(200) NOT NULL,
    "city" VARCHAR(100) NOT NULL,
    "latitude" DOUBLE PRECISION NOT NULL,
    "longitude" DOUBLE PRECISION NOT NULL,
    "start_date" DATE NOT NULL,
    "planned_end_date" DATE NOT NULL,
    "budget_aud" DECIMAL(14,2) NOT NULL,
    "project_type" VARCHAR(100) NOT NULL,
    "project_manager" VARCHAR(200) NOT NULL,

    CONSTRAINT "projects_pkey" PRIMARY KEY ("project_id")
);

-- CreateTable
CREATE TABLE "tasks" (
    "task_id" VARCHAR(20) NOT NULL,
    "project_id" VARCHAR(20) NOT NULL,
    "task_name" VARCHAR(200) NOT NULL,
    "task_type" VARCHAR(100) NOT NULL,
    "planned_start" DATE NOT NULL,
    "planned_end" DATE NOT NULL,
    "actual_start" DATE,
    "actual_end" DATE,
    "actual_progress_pct" DOUBLE PRECISION NOT NULL DEFAULT 0,
    "assigned_crew" VARCHAR(100) NOT NULL,
    "location" VARCHAR(200) NOT NULL,
    "is_critical_path" BOOLEAN NOT NULL DEFAULT false,
    "notes" TEXT,

    CONSTRAINT "tasks_pkey" PRIMARY KEY ("task_id")
);

-- CreateTable
CREATE TABLE "task_dependencies" (
    "predecessor_id" VARCHAR(20) NOT NULL,
    "successor_id" VARCHAR(20) NOT NULL,

    CONSTRAINT "task_dependencies_pkey" PRIMARY KEY ("predecessor_id","successor_id")
);

-- CreateTable
CREATE TABLE "defects" (
    "defect_id" VARCHAR(20) NOT NULL,
    "project_id" VARCHAR(20) NOT NULL,
    "task_id" VARCHAR(20),
    "defect_type" VARCHAR(30) NOT NULL,
    "severity" VARCHAR(20) NOT NULL,
    "description" TEXT NOT NULL,
    "reported_date" DATE NOT NULL,
    "resolved_date" DATE,
    "status" VARCHAR(20) NOT NULL,
    "reported_by" VARCHAR(200) NOT NULL,
    "cost_to_fix_aud" DECIMAL(14,2) NOT NULL DEFAULT 0,

    CONSTRAINT "defects_pkey" PRIMARY KEY ("defect_id")
);

-- CreateTable
CREATE TABLE "compliance_records" (
    "compliance_id" VARCHAR(20) NOT NULL,
    "project_id" VARCHAR(20) NOT NULL,
    "regulation_code" VARCHAR(50) NOT NULL,
    "regulation_name" VARCHAR(200) NOT NULL,
    "category" VARCHAR(100) NOT NULL,
    "status" VARCHAR(20) NOT NULL,
    "last_checked" DATE NOT NULL,
    "due_date" DATE NOT NULL,
    "responsible_party" VARCHAR(200) NOT NULL,
    "notes" TEXT,

    CONSTRAINT "compliance_records_pkey" PRIMARY KEY ("compliance_id")
);

-- CreateTable
CREATE TABLE "users" (
    "id" VARCHAR(50) NOT NULL,
    "name" VARCHAR(200) NOT NULL,
    "role" "Role" NOT NULL,
    "all_projects" BOOLEAN NOT NULL DEFAULT false,
    "crew" VARCHAR(100),
    "slack_id" VARCHAR(30),
    "disabled" BOOLEAN NOT NULL DEFAULT false,
    "created_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ(3) NOT NULL,

    CONSTRAINT "users_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "user_projects" (
    "user_id" VARCHAR(50) NOT NULL,
    "project_id" VARCHAR(20) NOT NULL,

    CONSTRAINT "user_projects_pkey" PRIMARY KEY ("user_id","project_id")
);

-- CreateTable
CREATE TABLE "api_keys" (
    "id" SERIAL NOT NULL,
    "user_id" VARCHAR(50) NOT NULL,
    "key_hash" CHAR(64) NOT NULL,
    "label" VARCHAR(100),
    "created_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "last_used_at" TIMESTAMPTZ(3),
    "revoked_at" TIMESTAMPTZ(3),

    CONSTRAINT "api_keys_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "audit_events" (
    "id" BIGSERIAL NOT NULL,
    "ts" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "surface" VARCHAR(20) NOT NULL,
    "user_id" VARCHAR(50),
    "role" VARCHAR(20),
    "action" VARCHAR(20) NOT NULL,
    "target" VARCHAR(100) NOT NULL,
    "args" JSONB NOT NULL DEFAULT '{}',
    "decision" VARCHAR(10) NOT NULL,
    "reason" TEXT,
    "duration_ms" DOUBLE PRECISION,
    "result_size" INTEGER,

    CONSTRAINT "audit_events_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "tasks_project_id_idx" ON "tasks"("project_id");

-- CreateIndex
CREATE INDEX "tasks_project_id_assigned_crew_idx" ON "tasks"("project_id", "assigned_crew");

-- CreateIndex
CREATE INDEX "task_dependencies_successor_id_idx" ON "task_dependencies"("successor_id");

-- CreateIndex
CREATE INDEX "defects_project_id_defect_type_idx" ON "defects"("project_id", "defect_type");

-- CreateIndex
CREATE INDEX "compliance_records_project_id_idx" ON "compliance_records"("project_id");

-- CreateIndex
CREATE UNIQUE INDEX "users_slack_id_key" ON "users"("slack_id");

-- CreateIndex
CREATE INDEX "user_projects_project_id_idx" ON "user_projects"("project_id");

-- CreateIndex
CREATE UNIQUE INDEX "api_keys_key_hash_key" ON "api_keys"("key_hash");

-- CreateIndex
CREATE INDEX "api_keys_user_id_idx" ON "api_keys"("user_id");

-- CreateIndex
CREATE INDEX "audit_events_ts_idx" ON "audit_events"("ts");

-- CreateIndex
CREATE INDEX "audit_events_user_id_ts_idx" ON "audit_events"("user_id", "ts");

-- AddForeignKey
ALTER TABLE "tasks" ADD CONSTRAINT "tasks_project_id_fkey" FOREIGN KEY ("project_id") REFERENCES "projects"("project_id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "task_dependencies" ADD CONSTRAINT "task_dependencies_predecessor_id_fkey" FOREIGN KEY ("predecessor_id") REFERENCES "tasks"("task_id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "task_dependencies" ADD CONSTRAINT "task_dependencies_successor_id_fkey" FOREIGN KEY ("successor_id") REFERENCES "tasks"("task_id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "defects" ADD CONSTRAINT "defects_project_id_fkey" FOREIGN KEY ("project_id") REFERENCES "projects"("project_id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "defects" ADD CONSTRAINT "defects_task_id_fkey" FOREIGN KEY ("task_id") REFERENCES "tasks"("task_id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "compliance_records" ADD CONSTRAINT "compliance_records_project_id_fkey" FOREIGN KEY ("project_id") REFERENCES "projects"("project_id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "user_projects" ADD CONSTRAINT "user_projects_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "user_projects" ADD CONSTRAINT "user_projects_project_id_fkey" FOREIGN KEY ("project_id") REFERENCES "projects"("project_id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "api_keys" ADD CONSTRAINT "api_keys_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- Data rules Prisma cannot express (kept in sync with src/domain/policy.ts).
ALTER TABLE "tasks" ADD CONSTRAINT "tasks_progress_range" CHECK ("actual_progress_pct" BETWEEN 0 AND 100);
ALTER TABLE "tasks" ADD CONSTRAINT "tasks_planned_dates" CHECK ("planned_end" >= "planned_start");
ALTER TABLE "task_dependencies" ADD CONSTRAINT "task_dependencies_no_self_edge" CHECK ("predecessor_id" <> "successor_id");
ALTER TABLE "defects" ADD CONSTRAINT "defects_type" CHECK ("defect_type" IN ('structural','electrical','plumbing','finish','civil'));
ALTER TABLE "defects" ADD CONSTRAINT "defects_severity" CHECK ("severity" IN ('critical','high','medium','low'));
ALTER TABLE "defects" ADD CONSTRAINT "defects_status" CHECK ("status" IN ('open','resolved'));
ALTER TABLE "compliance_records" ADD CONSTRAINT "compliance_records_status" CHECK ("status" IN ('compliant','non_compliant','in_review'));
ALTER TABLE "users" ADD CONSTRAINT "users_all_projects_admin_only" CHECK (NOT "all_projects" OR "role" = 'admin');
ALTER TABLE "users" ADD CONSTRAINT "users_worker_has_crew" CHECK ("role" <> 'worker' OR "crew" IS NOT NULL);
ALTER TABLE "audit_events" ADD CONSTRAINT "audit_events_decision" CHECK ("decision" IN ('allow','deny','error'));
