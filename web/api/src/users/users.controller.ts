import {
  BadRequestException, Body, Controller, Get, NotFoundException, Param, Patch, Post, Query,
} from '@nestjs/common';
import {
  ArrayNotEmpty, IsArray, IsBoolean, IsIn, IsOptional, IsString, Length, Matches,
} from 'class-validator';
import { AuditService } from '../audit/audit.service';
import { AccessService } from '../auth/access.service';
import { CurrentUser } from '../auth/auth.guard';
import { UserDirectory } from '../auth/user-directory.service';
import { ALL_PROJECTS, can, PolicyError, ROLES, type Principal, type UserEntry } from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';

class UpdateUserDto {
  @IsOptional() @IsString() @Length(1, 200) name?: string;
  @IsOptional() @IsIn(ROLES as unknown as string[]) role?: string;
  /** "*" (admins only) or a list of project ids */
  @IsOptional() projects?: string | string[];
  @IsOptional() @IsString() crew?: string | null;
  @IsOptional() @IsBoolean() disabled?: boolean;
}

class CreateUserDto extends UpdateUserDto {
  @IsString() @Matches(/^[a-z0-9][a-z0-9._-]{1,49}$/, { message: 'id: lowercase letters, digits, . _ -' })
  id: string;
  @IsIn(ROLES as unknown as string[]) declare role: string;
}

class ProjectListDto {
  @IsArray() @ArrayNotEmpty() @IsString({ each: true }) projects: string[];
}

/** Public view of a users.json entry: never returns API key hashes. */
function userView(u: UserEntry) {
  return {
    id: u.id,
    name: u.name ?? u.id,
    role: u.role,
    projects: u.projects,
    crew: u.crew ?? null,
    slackLinked: Boolean(u.slack_id),
    apiKeys: u.api_key_sha256?.length ?? 0,
    disabled: Boolean(u.disabled),
  };
}

@Controller()
export class UsersController {
  constructor(
    private readonly users: UserDirectory,
    private readonly db: PrismaService,
    private readonly access: AccessService,
    private readonly audit: AuditService,
  ) {}

  private requireAdmin(p: Principal, target: string, args: Record<string, unknown> = {}) {
    return this.access.require(can(p, 'users.manage'), p, target, args, 'admin only');
  }

  @Get('users')
  async list(@CurrentUser() p: Principal) {
    await this.requireAdmin(p, 'users.list');
    const crews = await this.db.task.findMany({ distinct: ['assignedCrew'], select: { assignedCrew: true } });
    return {
      users: this.users.entries().map(userView),
      crews: crews.map((c) => c.assignedCrew).sort(),
    };
  }

  @Post('users')
  async create(@CurrentUser() p: Principal, @Body() body: CreateUserDto) {
    await this.requireAdmin(p, 'users.create', { id: body.id });
    await this.checkProjects(body.projects);
    const entry: UserEntry = { id: body.id, name: body.name ?? body.id, role: body.role, projects: body.projects ?? [] };
    if (body.crew) entry.crew = body.crew;
    const users = this.apply((list) => {
      if (list.some((u) => u.id === body.id)) throw new PolicyError(`user ${body.id} already exists`);
      list.push(entry);
    });
    await this.audit.record(p, 'users.create', { id: body.id, role: body.role }, 'allow');
    return userView(users.find((u) => u.id === body.id)!);
  }

  @Patch('users/:id')
  async update(@CurrentUser() p: Principal, @Param('id') id: string, @Body() body: UpdateUserDto) {
    await this.requireAdmin(p, 'users.update', { id });
    // Guard against an admin locking everyone (including themselves) out.
    if (id === p.userId && ((body.role && body.role !== 'admin') || body.disabled)) {
      throw new BadRequestException('you cannot demote or disable your own account');
    }
    await this.checkProjects(body.projects);
    const users = this.apply((list) => {
      const u = list.find((x) => x.id === id);
      if (!u) throw new NotFoundException(`user ${id} not found`);
      if (body.name !== undefined) u.name = body.name;
      if (body.role !== undefined) u.role = body.role;
      if (body.projects !== undefined) u.projects = body.projects;
      if (body.crew !== undefined) {
        if (body.crew) u.crew = body.crew;
        else delete u.crew;
      }
      if (body.disabled !== undefined) {
        if (body.disabled) u.disabled = true;
        else delete u.disabled;
      }
      // Moving off admin with "*" scope must pick explicit projects.
      if (u.role !== 'admin' && u.projects === ALL_PROJECTS) {
        throw new PolicyError('only admins may have access to all projects; choose projects');
      }
    });
    await this.audit.record(p, 'users.update', { id, fields: Object.keys(body) }, 'allow');
    return userView(users.find((u) => u.id === id)!);
  }

  @Post('users/:id/projects')
  async setProjects(@CurrentUser() p: Principal, @Param('id') id: string, @Body() body: ProjectListDto) {
    return this.update(p, id, { projects: body.projects });
  }

  @Get('audit')
  async auditLog(@CurrentUser() p: Principal, @Query('limit') limit = '200') {
    await this.access.require(can(p, 'audit.view'), p, 'audit.view', {}, 'admin only');
    return this.audit.recent(Math.min(1000, Math.max(1, Number(limit) || 200)));
  }

  private apply(change: (users: UserEntry[]) => void): UserEntry[] {
    try {
      return this.users.update(change);
    } catch (err) {
      if (err instanceof PolicyError) throw new BadRequestException(err.message);
      throw err;
    }
  }

  private async checkProjects(projects: string | string[] | undefined) {
    if (projects === undefined || projects === ALL_PROJECTS) return;
    if (!Array.isArray(projects) || projects.some((x) => typeof x !== 'string')) {
      throw new BadRequestException('projects must be "*" or a list of project ids');
    }
    const found = await this.db.project.count({ where: { projectId: { in: projects } } });
    if (found !== new Set(projects).size) throw new BadRequestException('unknown project id in projects');
  }
}
