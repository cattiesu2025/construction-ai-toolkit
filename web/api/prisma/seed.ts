/**
 * Seed construction_app with the bundled sample dataset (data/*.csv,
 * data/task_dependencies.json) and the starting users (config/users.json).
 *
 *   npx prisma db seed            load into an empty database (no-op otherwise)
 *   npx prisma db seed -- --reset replace project data and users
 *
 * Python reads the same CSV files as its offline fixture, so the two stay
 * in step without sharing a database.
 */
import { PrismaClient } from '@prisma/client';
import { parse } from 'csv-parse/sync';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ROOT = resolve(__dirname, '..', '..', '..');
const DATA = resolve(ROOT, 'data');
const USERS = resolve(process.env.USERS_FILE ?? resolve(ROOT, 'config', 'users.json'));

const db = new PrismaClient();

type Row = Record<string, string>;
const csv = (file: string): Row[] => parse(readFileSync(resolve(DATA, file)), { columns: true, skip_empty_lines: true });
const day = (s: string) => new Date(`${s}T00:00:00Z`);
const optDay = (s: string) => (s ? day(s) : null);
const opt = (s: string) => s || null;

interface UserJson {
  id: string;
  name?: string;
  role: string; // a roles.id (the migration creates admin, pm, worker)
  projects: '*' | string[];
  crew?: string;
  slack_id?: string;
  disabled?: boolean;
  api_key_sha256?: string[];
}

async function seedProjects() {
  await db.project.createMany({
    data: csv('projects.csv').map((r) => ({
      projectId: r.project_id,
      projectName: r.project_name,
      client: r.client,
      location: r.location,
      city: r.city,
      latitude: Number(r.latitude),
      longitude: Number(r.longitude),
      startDate: day(r.start_date),
      plannedEndDate: day(r.planned_end_date),
      budgetAud: r.budget_aud,
      projectType: r.project_type,
      projectManager: r.project_manager,
    })),
  });
  await db.task.createMany({
    data: csv('tasks.csv').map((r) => ({
      taskId: r.task_id,
      projectId: r.project_id,
      taskName: r.task_name,
      taskType: r.task_type,
      plannedStart: day(r.planned_start),
      plannedEnd: day(r.planned_end),
      actualStart: optDay(r.actual_start),
      actualEnd: optDay(r.actual_end),
      actualProgressPct: r.actual_progress_pct ? Number(r.actual_progress_pct) : 0,
      assignedCrew: r.assigned_crew,
      location: r.location,
      isCriticalPath: r.is_critical_path.trim().toLowerCase() === 'true',
      notes: opt(r.notes),
    })),
  });
  const graph = JSON.parse(readFileSync(resolve(DATA, 'task_dependencies.json'), 'utf8')) as Record<
    string,
    { predecessors: string[]; successors: string[] }
  >;
  const edges = new Set<string>();
  for (const [id, node] of Object.entries(graph)) {
    node.predecessors.forEach((p) => edges.add(`${p}>${id}`));
    node.successors.forEach((s) => edges.add(`${id}>${s}`));
  }
  await db.taskDependency.createMany({
    data: [...edges].map((e) => {
      const [predecessorId, successorId] = e.split('>');
      return { predecessorId, successorId };
    }),
  });
  await db.defect.createMany({
    data: csv('defects.csv').map((r) => ({
      defectId: r.defect_id,
      projectId: r.project_id,
      taskId: opt(r.task_id),
      defectType: r.defect_type,
      severity: r.severity,
      description: r.description,
      reportedDate: day(r.reported_date),
      resolvedDate: optDay(r.resolved_date),
      status: r.status,
      reportedBy: r.reported_by,
      costToFixAud: r.cost_to_fix_aud || '0',
    })),
  });
  await db.complianceRecord.createMany({
    data: csv('compliance.csv').map((r) => ({
      complianceId: r.compliance_id,
      projectId: r.project_id,
      regulationCode: r.regulation_code,
      regulationName: r.regulation_name,
      category: r.category,
      status: r.status,
      lastChecked: day(r.last_checked),
      dueDate: day(r.due_date),
      responsibleParty: r.responsible_party,
      notes: opt(r.notes),
    })),
  });
}

async function seedUsers() {
  const { users } = JSON.parse(readFileSync(USERS, 'utf8')) as { users: UserJson[] };
  for (const u of users) {
    await db.user.create({
      data: {
        id: u.id,
        name: u.name ?? u.id,
        role: u.role,
        allProjects: u.projects === '*',
        crew: u.crew ?? null,
        slackId: u.slack_id ?? null,
        disabled: Boolean(u.disabled),
        projects: u.projects === '*' ? undefined : { create: u.projects.map((projectId) => ({ projectId })) },
        apiKeys: { create: (u.api_key_sha256 ?? []).map((keyHash) => ({ keyHash, label: 'imported' })) },
      },
    });
  }
  return users.length;
}

async function main() {
  const reset = process.argv.includes('--reset');
  if (reset) {
    await db.$transaction([db.user.deleteMany(), db.project.deleteMany()]); // cascades
  }
  if ((await db.project.count()) === 0) {
    await seedProjects();
    console.log('seeded project data');
  } else {
    console.log('project data present — unchanged (use -- --reset to replace)');
  }
  if ((await db.user.count()) === 0) {
    console.log(`seeded ${await seedUsers()} users from ${USERS}`);
  }
}

main()
  .catch((err) => {
    console.error(err);
    process.exitCode = 1;
  })
  .finally(() => db.$disconnect());
