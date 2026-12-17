import { Controller, Get, NotFoundException, Param, Query } from '@nestjs/common';
import type { ComplianceRecord, Defect, Project, Task } from '@prisma/client';
import { Internal } from '../auth/auth.guard';
import { toIsoDate } from '../domain/schedule';
import { PrismaService } from '../prisma/prisma.service';

/*
 * Read-only project data for the AI service (service token only).
 *
 * Rows use the snake_case column names, ISO dates and plain numbers the
 * Python tools were written against, so the AI service's data layer can
 * swap its source without touching any tool.
 */

const projectRow = (p: Project) => ({
  project_id: p.projectId,
  project_name: p.projectName,
  client: p.client,
  location: p.location,
  city: p.city,
  latitude: p.latitude,
  longitude: p.longitude,
  start_date: toIsoDate(p.startDate),
  planned_end_date: toIsoDate(p.plannedEndDate),
  budget_aud: Number(p.budgetAud),
  project_type: p.projectType,
  project_manager: p.projectManager,
});

const taskRow = (t: Task) => ({
  task_id: t.taskId,
  project_id: t.projectId,
  task_name: t.taskName,
  task_type: t.taskType,
  planned_start: toIsoDate(t.plannedStart),
  planned_end: toIsoDate(t.plannedEnd),
  actual_start: toIsoDate(t.actualStart),
  actual_end: toIsoDate(t.actualEnd),
  actual_progress_pct: t.actualProgressPct,
  assigned_crew: t.assignedCrew,
  location: t.location,
  is_critical_path: t.isCriticalPath,
  notes: t.notes,
});

const defectRow = (d: Defect) => ({
  defect_id: d.defectId,
  project_id: d.projectId,
  task_id: d.taskId,
  defect_type: d.defectType,
  severity: d.severity,
  description: d.description,
  reported_date: toIsoDate(d.reportedDate),
  resolved_date: toIsoDate(d.resolvedDate),
  status: d.status,
  reported_by: d.reportedBy,
  cost_to_fix_aud: Number(d.costToFixAud),
});

const complianceRow = (c: ComplianceRecord) => ({
  compliance_id: c.complianceId,
  project_id: c.projectId,
  regulation_code: c.regulationCode,
  regulation_name: c.regulationName,
  category: c.category,
  status: c.status,
  last_checked: toIsoDate(c.lastChecked),
  due_date: toIsoDate(c.dueDate),
  responsible_party: c.responsibleParty,
  notes: c.notes,
});

@Internal()
@Controller('internal')
export class InternalController {
  constructor(private readonly db: PrismaService) {}

  @Get('projects')
  async projects() {
    const rows = await this.db.project.findMany({ orderBy: { projectId: 'asc' } });
    return rows.map(projectRow);
  }

  /** Everything the tools need about one project, in one round trip. */
  @Get('projects/:id/snapshot')
  async snapshot(@Param('id') id: string) {
    const p = await this.db.project.findUnique({
      where: { projectId: id },
      include: {
        tasks: { orderBy: { taskId: 'asc' } },
        defects: { orderBy: { defectId: 'asc' } },
        compliance: { orderBy: { complianceId: 'asc' } },
      },
    });
    if (!p) throw new NotFoundException(`project ${id} not found`);
    const edges = await this.db.taskDependency.findMany({
      where: { successor: { projectId: id } },
      orderBy: [{ predecessorId: 'asc' }, { successorId: 'asc' }],
    });
    return {
      project: projectRow(p),
      tasks: p.tasks.map(taskRow),
      dependencies: edges.map((e) => [e.predecessorId, e.successorId]),
      defects: p.defects.map(defectRow),
      compliance: p.compliance.map(complianceRow),
    };
  }

  /** Tasks by id, from any project (?ids=T001,T002). */
  @Get('tasks')
  async tasks(@Query('ids') ids = '') {
    const list = ids.split(',').map((s) => s.trim()).filter(Boolean);
    if (!list.length) return [];
    const rows = await this.db.task.findMany({ where: { taskId: { in: list } }, orderBy: { taskId: 'asc' } });
    return rows.map(taskRow);
  }

  /**
   * The regulation register: distinct (code, name, category) across every
   * project's compliance records. Reference data — no per-project columns.
   */
  @Get('regulation-register')
  async register(@Query('q') q = '') {
    const needle = q.toLowerCase();
    const rows = await this.db.complianceRecord.findMany({
      where: needle
        ? {
            OR: [
              { regulationCode: { contains: needle, mode: 'insensitive' } },
              { regulationName: { contains: needle, mode: 'insensitive' } },
              { category: { contains: needle, mode: 'insensitive' } },
            ],
          }
        : {},
      distinct: ['regulationCode', 'regulationName', 'category'],
      select: { regulationCode: true, regulationName: true, category: true },
      orderBy: { regulationCode: 'asc' },
    });
    return rows.map((r) => ({ regulation_code: r.regulationCode, regulation_name: r.regulationName, category: r.category }));
  }
}
