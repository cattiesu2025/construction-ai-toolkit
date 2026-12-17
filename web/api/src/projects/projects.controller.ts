import { Controller, Get, NotFoundException, Param } from '@nestjs/common';
import { Prisma } from '@prisma/client';
import { AccessService } from '../auth/access.service';
import { CurrentUser } from '../auth/auth.guard';
import { asOf } from '../config';
import {
  ALL_PROJECTS, canEditTasks, canSeeProject, canSeeTask, canUpdateProgress, type Principal,
} from '../domain/policy';
import {
  isOverdue, plannedProgressPct, summariseProgress, toIsoDate,
} from '../domain/schedule';
import { PrismaService } from '../prisma/prisma.service';

type TaskRow = Prisma.TaskGetPayload<object>;

export function taskView(t: TaskRow, today: Date, p: Principal) {
  return {
    taskId: t.taskId,
    projectId: t.projectId,
    taskName: t.taskName,
    taskType: t.taskType,
    plannedStart: toIsoDate(t.plannedStart),
    plannedEnd: toIsoDate(t.plannedEnd),
    actualStart: toIsoDate(t.actualStart),
    actualEnd: toIsoDate(t.actualEnd),
    actualProgressPct: t.actualProgressPct,
    plannedProgressPct: Math.round(plannedProgressPct(t, today)),
    assignedCrew: t.assignedCrew,
    location: t.location,
    isCriticalPath: t.isCriticalPath,
    notes: t.notes,
    overdue: isOverdue(t, today),
    canEdit: canEditTasks(p, t.projectId),
    canUpdateProgress: canUpdateProgress(p, t),
  };
}

@Controller('projects')
export class ProjectsController {
  constructor(
    private readonly db: PrismaService,
    private readonly access: AccessService,
  ) {}

  private scopeWhere(p: Principal): Prisma.ProjectWhereInput {
    return p.projects === ALL_PROJECTS ? {} : { projectId: { in: [...p.projects] } };
  }

  /** Portfolio view: one row per project in scope, with progress and risk counts. */
  @Get()
  async list(@CurrentUser() p: Principal) {
    const today = asOf();
    const projects = await this.db.project.findMany({
      where: this.scopeWhere(p),
      orderBy: { projectId: 'asc' },
      include: {
        tasks: true,
        defects: { where: { status: 'open' }, select: { severity: true } },
        compliance: { select: { status: true } },
      },
    });
    return projects.map((proj) => {
      const tasks = proj.tasks.filter((t) => canSeeTask(p, t));
      return {
        projectId: proj.projectId,
        projectName: proj.projectName,
        client: proj.client,
        city: proj.city,
        location: proj.location,
        projectType: proj.projectType,
        projectManager: proj.projectManager,
        startDate: toIsoDate(proj.startDate),
        plannedEndDate: toIsoDate(proj.plannedEndDate),
        budgetAud: Number(proj.budgetAud),
        taskCount: tasks.length,
        completedTasks: tasks.filter((t) => t.actualProgressPct >= 100).length,
        overdueTasks: tasks.filter((t) => isOverdue(t, today)).length,
        criticalOverdue: tasks.filter((t) => t.isCriticalPath && isOverdue(t, today)).length,
        // Workers see schedule data only, as on the agent surfaces.
        openDefects: p.role === 'worker' ? null : countBy(proj.defects.map((d) => d.severity)),
        compliance: p.role === 'worker' ? null : countBy(proj.compliance.map((c) => c.status)),
        progress: summariseProgress(tasks, today),
        canEdit: canEditTasks(p, proj.projectId),
      };
    });
  }

  @Get(':id')
  async detail(@CurrentUser() p: Principal, @Param('id') id: string) {
    // Out of scope → 403 whether or not the project exists: don't reveal what exists.
    if (!canSeeProject(p, id)) {
      await this.access.require(false, p, 'project.view', { project_id: id }, `no access to project ${id}`);
    }
    const proj = await this.db.project.findUnique({
      where: { projectId: id },
      include: {
        tasks: { orderBy: { plannedStart: 'asc' } },
        defects: { orderBy: { reportedDate: 'desc' } },
        compliance: { orderBy: { dueDate: 'asc' } },
      },
    });
    if (!proj) throw new NotFoundException(`project ${id} not found`);
    const today = asOf();
    const tasks = proj.tasks.filter((t) => canSeeTask(p, t));
    const visible = new Set(tasks.map((t) => t.taskId));
    const deps = await this.db.taskDependency.findMany({
      where: { predecessorId: { in: [...visible] }, successorId: { in: [...visible] } },
    });
    const hideRisk = p.role === 'worker';
    return {
      projectId: proj.projectId,
      projectName: proj.projectName,
      client: proj.client,
      city: proj.city,
      location: proj.location,
      projectType: proj.projectType,
      projectManager: proj.projectManager,
      startDate: toIsoDate(proj.startDate),
      plannedEndDate: toIsoDate(proj.plannedEndDate),
      budgetAud: Number(proj.budgetAud),
      asOfDate: toIsoDate(today),
      progress: summariseProgress(tasks, today),
      canEdit: canEditTasks(p, proj.projectId),
      scopedToCrew: p.role === 'worker' ? p.crew : null,
      tasks: tasks.map((t) => taskView(t, today, p)),
      dependencies: deps.map((d) => ({ predecessorId: d.predecessorId, successorId: d.successorId })),
      defects: hideRisk
        ? null
        : proj.defects.map((d) => ({
            defectId: d.defectId,
            taskId: d.taskId,
            defectType: d.defectType,
            severity: d.severity,
            status: d.status,
            description: d.description,
            reportedDate: toIsoDate(d.reportedDate),
            costToFixAud: Number(d.costToFixAud),
          })),
      compliance: hideRisk
        ? null
        : proj.compliance.map((c) => ({
            complianceId: c.complianceId,
            regulationCode: c.regulationCode,
            regulationName: c.regulationName,
            category: c.category,
            status: c.status,
            dueDate: toIsoDate(c.dueDate),
            responsibleParty: c.responsibleParty,
          })),
    };
  }
}

function countBy(values: string[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const v of values) out[v] = (out[v] ?? 0) + 1;
  return out;
}
