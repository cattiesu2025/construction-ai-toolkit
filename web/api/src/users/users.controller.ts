import {
  BadRequestException, Body, ConflictException, Controller, Delete, Get, NotFoundException, Param,
  ParseIntPipe, Patch, Post, Query,
} from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import {
  IsArray, IsBoolean, IsOptional, IsString, Length, Matches, ValidateIf,
} from 'class-validator';
import { AuditService } from '../audit/audit.service';
import { AccessService, CallerCtx, type Caller } from '../auth/access.service';
import { roleInclude, toRoleShape, UsersService } from '../auth/users.service';
import { can, effectivePermissions, PolicyError, validateUser, type UserShape } from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';

class UpdateUserDto {
  @IsOptional() @IsString() @Length(1, 200) name?: string;
  @IsOptional() @IsString() role?: string;
  @IsOptional() @IsBoolean() allProjects?: boolean;
  @IsOptional() @IsArray() @IsString({ each: true }) projects?: string[];
  @IsOptional() @ValidateIf((_, v) => v !== null) @IsString() crew?: string | null;
  @IsOptional() @ValidateIf((_, v) => v !== null) @IsString() @Length(1, 30) slackId?: string | null;
  @IsOptional() @IsBoolean() disabled?: boolean;
}

class CreateUserDto extends UpdateUserDto {
  @IsString() @Matches(/^[a-z0-9][a-z0-9._-]{1,49}$/, { message: 'id: lowercase letters, digits, . _ -' })
  id: string;
  @IsString() @Length(1, 200) declare name: string;
  @IsString() declare role: string;
}

class IssueKeyDto {
  @IsOptional() @IsString() @Length(1, 100) label?: string;
}

const userInclude = {
  projects: { select: { projectId: true }, orderBy: { projectId: 'asc' } },
  apiKeys: { orderBy: { createdAt: 'desc' } },
} satisfies Prisma.UserInclude;
type UserRow = Prisma.UserGetPayload<{ include: typeof userInclude }>;

/** Never returns key hashes. */
function userView(u: UserRow) {
  return {
    id: u.id,
    name: u.name,
    role: u.role,
    projects: u.allProjects ? '*' : u.projects.map((p) => p.projectId),
    crew: u.crew,
    slackId: u.slackId,
    disabled: u.disabled,
    apiKeys: u.apiKeys.map((k) => ({
      id: k.id,
      label: k.label,
      createdAt: k.createdAt.toISOString(),
      lastUsedAt: k.lastUsedAt?.toISOString() ?? null,
      revoked: Boolean(k.revokedAt),
    })),
  };
}

@Controller()
export class UsersController {
  constructor(
    private readonly db: PrismaService,
    private readonly users: UsersService,
    private readonly access: AccessService,
    private readonly audit: AuditService,
  ) {}

  private requireAdmin(c: Caller, target: string, args: Record<string, unknown> = {}) {
    return this.access.require(can(c.principal, 'users.manage'), c, target, args, 'admin only');
  }

  @Get('users')
  async list(@CallerCtx() c: Caller) {
    await this.requireAdmin(c, 'users.list');
    const [users, crews, projects] = await Promise.all([
      this.db.user.findMany({ include: userInclude, orderBy: { id: 'asc' } }),
      this.db.task.findMany({ distinct: ['assignedCrew'], select: { assignedCrew: true }, orderBy: { assignedCrew: 'asc' } }),
      this.db.project.findMany({ select: { projectId: true, projectName: true }, orderBy: { projectId: 'asc' } }),
    ]);
    return { users: users.map(userView), crews: crews.map((x) => x.assignedCrew), projects };
  }

  @Post('users')
  async create(@CallerCtx() c: Caller, @Body() body: CreateUserDto) {
    await this.requireAdmin(c, 'users.create', { id: body.id });
    const role = await this.role(body.role);
    const shape = {
      allProjects: Boolean(body.allProjects),
      projects: body.projects ?? [],
      crew: role.crewScoped ? body.crew ?? null : null,
    };
    this.validate(shape, role);
    await this.checkProjects(shape.projects);
    if (await this.db.user.findUnique({ where: { id: body.id } })) throw new ConflictException(`user ${body.id} already exists`);
    const user = await this.db.user.create({
      data: {
        id: body.id,
        name: body.name,
        role: role.id,
        allProjects: shape.allProjects,
        crew: shape.crew,
        slackId: body.slackId || null,
        projects: shape.allProjects ? undefined : { create: shape.projects.map((projectId) => ({ projectId })) },
      },
      include: userInclude,
    });
    await this.access.allow(c, 'users.create', { id: body.id, role: body.role });
    return userView(user);
  }

  @Patch('users/:id')
  async update(@CallerCtx() c: Caller, @Param('id') id: string, @Body() body: UpdateUserDto) {
    await this.requireAdmin(c, 'users.update', { id });
    const current = await this.db.user.findUnique({ where: { id }, include: userInclude });
    if (!current) throw new NotFoundException(`user ${id} not found`);
    const role = await this.role(body.role ?? current.role);
    // Guard against an admin locking everyone (including themselves) out.
    if (id === c.principal.userId && (body.disabled || !effectivePermissions(role).has('users.manage'))) {
      throw new BadRequestException('you cannot disable your own account or take away your own users.manage');
    }

    // An explicit request for all projects is validated (and refused if the role doesn't allow it).
    const allProjects = body.allProjects ?? (role.allProjectsAllowed && current.allProjects);
    const projects = body.projects ?? current.projects.map((p) => p.projectId);
    const crew = role.crewScoped ? (body.crew !== undefined ? body.crew : current.crew) : null;
    this.validate({ allProjects, projects, crew }, role);
    await this.checkProjects(projects);

    const user = await this.db.$transaction(async (tx) => {
      await tx.userProject.deleteMany({ where: { userId: id } });
      return tx.user.update({
        where: { id },
        data: {
          name: body.name,
          role: role.id,
          allProjects,
          crew,
          slackId: body.slackId === undefined ? undefined : body.slackId || null,
          disabled: body.disabled,
          projects: allProjects ? undefined : { create: projects.map((projectId) => ({ projectId })) },
        },
        include: userInclude,
      });
    });
    await this.access.allow(c, 'users.update', { id, fields: Object.entries(body).filter(([, v]) => v !== undefined).map(([k]) => k) });
    return userView(user);
  }

  /** Issue a personal API key. The plaintext is in this response only. */
  @Post('users/:id/api-keys')
  async issueKey(@CallerCtx() c: Caller, @Param('id') id: string, @Body() body: IssueKeyDto) {
    // Admins issue keys for anyone; everyone may issue their own.
    const allowed = id === c.principal.userId || can(c.principal, 'users.manage');
    await this.access.require(allowed, c, 'api_key.issue', { id }, 'admin only');
    if (!(await this.db.user.findUnique({ where: { id } }))) throw new NotFoundException(`user ${id} not found`);
    const issued = await this.users.issueApiKey(id, body.label ?? null);
    await this.access.allow(c, 'api_key.issue', { id, key_id: issued.id });
    return issued;
  }

  @Delete('users/:id/api-keys/:keyId')
  async revokeKey(@CallerCtx() c: Caller, @Param('id') id: string, @Param('keyId', ParseIntPipe) keyId: number) {
    const allowed = id === c.principal.userId || can(c.principal, 'users.manage');
    await this.access.require(allowed, c, 'api_key.revoke', { id, key_id: keyId }, 'admin only');
    const { count } = await this.db.apiKey.updateMany({
      where: { id: keyId, userId: id, revokedAt: null },
      data: { revokedAt: new Date() },
    });
    if (!count) throw new NotFoundException('active key not found');
    await this.access.allow(c, 'api_key.revoke', { id, key_id: keyId });
    return { revoked: keyId };
  }

  @Get('audit')
  async auditLog(
    @CallerCtx() c: Caller,
    @Query('limit') limit = '200',
    @Query('surface') surface?: string,
    @Query('decision') decision?: string,
  ) {
    await this.access.require(can(c.principal, 'audit.view'), c, 'audit.view', {}, 'admin only');
    return this.audit.recent(Math.min(1000, Math.max(1, Number(limit) || 200)), { surface, decision });
  }

  private async role(id: string) {
    const row = await this.db.role.findUnique({ where: { id }, include: roleInclude });
    if (!row) throw new BadRequestException(`unknown role '${id}'`);
    return toRoleShape(row);
  }

  private validate(shape: UserShape, role: Parameters<typeof validateUser>[1]) {
    try {
      validateUser(shape, role);
    } catch (err) {
      if (err instanceof PolicyError) throw new BadRequestException(err.message);
      throw err;
    }
  }

  private async checkProjects(projects: string[]) {
    if (!projects.length) return;
    const found = await this.db.project.count({ where: { projectId: { in: projects } } });
    if (found !== new Set(projects).size) throw new BadRequestException('unknown project id in projects');
  }
}
