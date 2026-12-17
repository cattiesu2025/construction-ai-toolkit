import {
  BadRequestException, Body, ConflictException, Controller, Delete, NotFoundException, Param, Patch, Post,
} from '@nestjs/common';
import {
  IsBoolean, IsISO8601, IsNumber, IsOptional, IsString, Length, Max, Min, ValidateIf,
} from 'class-validator';
import { AuditService } from '../audit/audit.service';
import { AccessService } from '../auth/access.service';
import { CurrentUser } from '../auth/auth.guard';
import { asOf } from '../config';
import { canEditTasks, canSeeTask, canUpdateProgress, type Principal } from '../domain/policy';
import { createsCycle, fromIsoDate, nextTaskId } from '../domain/schedule';
import { taskView } from '../projects/projects.controller';
import { PrismaService } from '../prisma/prisma.service';

class CreateTaskDto {
  @IsString() @Length(1, 200) taskName: string;
  @IsString() @Length(1, 100) taskType: string;
  @IsISO8601({ strict: true }) plannedStart: string;
  @IsISO8601({ strict: true }) plannedEnd: string;
  @IsString() @Length(1, 100) assignedCrew: string;
  @IsString() @Length(1, 200) location: string;
  @IsOptional() @IsBoolean() isCriticalPath?: boolean;
  @IsOptional() @IsString() notes?: string;
}

/** Fields anyone with task.progress may change. */
const PROGRESS_FIELDS = ['actualStart', 'actualEnd', 'actualProgressPct', 'notes'] as const;

class UpdateTaskDto {
  @IsOptional() @IsString() @Length(1, 200) taskName?: string;
  @IsOptional() @IsString() @Length(1, 100) taskType?: string;
  @IsOptional() @IsISO8601({ strict: true }) plannedStart?: string;
  @IsOptional() @IsISO8601({ strict: true }) plannedEnd?: string;
  @IsOptional() @IsString() @Length(1, 100) assignedCrew?: string;
  @IsOptional() @IsString() @Length(1, 200) location?: string;
  @IsOptional() @IsBoolean() isCriticalPath?: boolean;
  // null clears the date
  @IsOptional() @ValidateIf((_, v) => v !== null) @IsISO8601({ strict: true }) actualStart?: string | null;
  @IsOptional() @ValidateIf((_, v) => v !== null) @IsISO8601({ strict: true }) actualEnd?: string | null;
  @IsOptional() @IsNumber() @Min(0) @Max(100) actualProgressPct?: number;
  @IsOptional() @ValidateIf((_, v) => v !== null) @IsString() notes?: string | null;
}

class DependencyDto {
  @IsString() predecessorId: string;
  @IsString() successorId: string;
}

const optDate = (s: string | null | undefined) => (s === undefined ? undefined : s === null ? null : fromIsoDate(s));

@Controller()
export class TasksController {
  constructor(
    private readonly db: PrismaService,
    private readonly access: AccessService,
    private readonly audit: AuditService,
  ) {}

  @Post('projects/:projectId/tasks')
  async create(@CurrentUser() p: Principal, @Param('projectId') projectId: string, @Body() body: CreateTaskDto) {
    await this.access.require(canEditTasks(p, projectId), p, 'task.create', { project_id: projectId },
      `role ${p.role} may not edit tasks in ${projectId}`);
    if (body.plannedEnd < body.plannedStart) throw new BadRequestException('plannedEnd is before plannedStart');
    if (!(await this.db.project.findUnique({ where: { projectId } }))) {
      throw new NotFoundException(`project ${projectId} not found`);
    }
    const task = await this.db.$transaction(async (tx) => {
      const ids = await tx.task.findMany({ select: { taskId: true } });
      return tx.task.create({
        data: {
          taskId: nextTaskId(ids.map((t) => t.taskId)),
          projectId,
          taskName: body.taskName,
          taskType: body.taskType,
          plannedStart: fromIsoDate(body.plannedStart),
          plannedEnd: fromIsoDate(body.plannedEnd),
          assignedCrew: body.assignedCrew,
          location: body.location,
          isCriticalPath: body.isCriticalPath ?? false,
          notes: body.notes || null,
        },
      });
    });
    await this.audit.record(p, 'task.create', { project_id: projectId, task_id: task.taskId }, 'allow');
    return taskView(task, asOf(), p);
  }

  @Patch('tasks/:taskId')
  async update(@CurrentUser() p: Principal, @Param('taskId') taskId: string, @Body() body: UpdateTaskDto) {
    const task = await this.loadVisible(p, taskId, 'task.update');
    const changed = Object.keys(body).filter((k) => (body as Record<string, unknown>)[k] !== undefined);
    const structural = changed.filter((k) => !(PROGRESS_FIELDS as readonly string[]).includes(k));
    if (structural.length) {
      await this.access.require(canEditTasks(p, task.projectId), p, 'task.update', { task_id: taskId, fields: changed },
        `role ${p.role} may only update progress fields`);
    } else {
      await this.access.require(canUpdateProgress(p, task), p, 'task.update', { task_id: taskId, fields: changed },
        `no permission to update task ${taskId}`);
    }

    const plannedStart = body.plannedStart ?? task.plannedStart.toISOString().slice(0, 10);
    const plannedEnd = body.plannedEnd ?? task.plannedEnd.toISOString().slice(0, 10);
    if (plannedEnd < plannedStart) throw new BadRequestException('plannedEnd is before plannedStart');

    const updated = await this.db.task.update({
      where: { taskId },
      data: {
        taskName: body.taskName,
        taskType: body.taskType,
        plannedStart: body.plannedStart ? fromIsoDate(body.plannedStart) : undefined,
        plannedEnd: body.plannedEnd ? fromIsoDate(body.plannedEnd) : undefined,
        assignedCrew: body.assignedCrew,
        location: body.location,
        isCriticalPath: body.isCriticalPath,
        actualStart: optDate(body.actualStart),
        actualEnd: optDate(body.actualEnd),
        actualProgressPct: body.actualProgressPct,
        notes: body.notes,
      },
    });
    await this.audit.record(p, 'task.update', { task_id: taskId, fields: changed }, 'allow');
    return taskView(updated, asOf(), p);
  }

  @Delete('tasks/:taskId')
  async remove(@CurrentUser() p: Principal, @Param('taskId') taskId: string) {
    const task = await this.loadVisible(p, taskId, 'task.delete');
    await this.access.require(canEditTasks(p, task.projectId), p, 'task.delete', { task_id: taskId },
      `role ${p.role} may not delete tasks`);
    await this.db.task.delete({ where: { taskId } }); // dependencies cascade; defects keep a NULL task
    await this.audit.record(p, 'task.delete', { task_id: taskId, project_id: task.projectId }, 'allow');
    return { deleted: taskId };
  }

  @Post('projects/:projectId/dependencies')
  async addDependency(@CurrentUser() p: Principal, @Param('projectId') projectId: string, @Body() body: DependencyDto) {
    const args = { project_id: projectId, predecessor_id: body.predecessorId, successor_id: body.successorId };
    await this.access.require(canEditTasks(p, projectId), p, 'dependency.create', args,
      `role ${p.role} may not edit dependencies in ${projectId}`);
    const tasks = await this.db.task.findMany({
      where: { taskId: { in: [body.predecessorId, body.successorId] } },
      select: { taskId: true, projectId: true },
    });
    if (tasks.length !== 2 || tasks.some((t) => t.projectId !== projectId)) {
      throw new BadRequestException('both tasks must exist and belong to this project');
    }
    const edges = await this.db.taskDependency.findMany({ where: { predecessor: { projectId } } });
    if (edges.some((e) => e.predecessorId === body.predecessorId && e.successorId === body.successorId)) {
      throw new ConflictException('dependency already exists');
    }
    if (createsCycle(edges, body)) {
      throw new BadRequestException(`${body.predecessorId} → ${body.successorId} would create a cycle`);
    }
    await this.db.taskDependency.create({ data: body });
    await this.audit.record(p, 'dependency.create', args, 'allow');
    return body;
  }

  @Delete('projects/:projectId/dependencies/:predecessorId/:successorId')
  async removeDependency(
    @CurrentUser() p: Principal,
    @Param('projectId') projectId: string,
    @Param('predecessorId') predecessorId: string,
    @Param('successorId') successorId: string,
  ) {
    const args = { project_id: projectId, predecessor_id: predecessorId, successor_id: successorId };
    await this.access.require(canEditTasks(p, projectId), p, 'dependency.delete', args,
      `role ${p.role} may not edit dependencies in ${projectId}`);
    const { count } = await this.db.taskDependency.deleteMany({
      where: { predecessorId, successorId, predecessor: { projectId } },
    });
    if (!count) throw new NotFoundException('dependency not found');
    await this.audit.record(p, 'dependency.delete', args, 'allow');
    return { deleted: true };
  }

  /** Load a task the principal may see; out of scope looks the same as missing. */
  private async loadVisible(p: Principal, taskId: string, target: string) {
    const task = await this.db.task.findUnique({ where: { taskId } });
    if (!task || !canSeeTask(p, task)) {
      if (task) await this.audit.record(p, target, { task_id: taskId }, 'deny', 'out of scope');
      throw new NotFoundException(`task ${taskId} not found`);
    }
    return task;
  }
}
