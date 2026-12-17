import {
  BadRequestException, Body, ConflictException, Controller, Delete, Get, NotFoundException, Param, Patch, Post,
} from '@nestjs/common';
import { IsArray, IsBoolean, IsOptional, IsString, Length } from 'class-validator';
import { AccessService, CallerCtx, type Caller } from '../auth/access.service';
import { roleInclude, toRoleShape } from '../auth/users.service';
import {
  AGENT_TOOLS, can, CREW_UNSAFE, effectivePermissions, PolicyError, validateRole, WEB_ACTIONS, type RoleShape,
} from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';

class UpdateRoleDto {
  @IsOptional() @IsString() @Length(1, 100) name?: string;
  @IsOptional() @IsString() @Length(0, 500) description?: string;
  @IsOptional() @IsBoolean() crewScoped?: boolean;
  @IsOptional() @IsBoolean() allProjectsAllowed?: boolean;
  @IsOptional() @IsArray() @IsString({ each: true }) permissions?: string[];
}

class CreateRoleDto extends UpdateRoleDto {
  @IsString() id: string;
  @IsString() @Length(1, 100) declare name: string;
}

/** Roles and what they grant. Admin only; every change is audited. */
@Controller('roles')
export class RolesController {
  constructor(
    private readonly db: PrismaService,
    private readonly access: AccessService,
  ) {}

  private requireAdmin(c: Caller, target: string, args: Record<string, unknown> = {}) {
    return this.access.require(can(c.principal, 'users.manage'), c, target, args, 'admin only');
  }

  @Get()
  async list(@CallerCtx() c: Caller) {
    await this.requireAdmin(c, 'roles.list');
    const rows = await this.db.role.findMany({
      include: { ...roleInclude, _count: { select: { users: true } } },
      orderBy: [{ system: 'desc' }, { createdAt: 'asc' }, { id: 'asc' }],
    });
    return {
      roles: rows.map((r) => ({
        ...toRoleShape(r),
        description: r.description,
        // what the role grants in effect: the system role holds everything
        permissions: [...effectivePermissions(toRoleShape(r))],
        userCount: r._count.users,
      })),
      webActions: WEB_ACTIONS,
      agentTools: AGENT_TOOLS,
      crewUnsafe: CREW_UNSAFE,
    };
  }

  @Post()
  async create(@CallerCtx() c: Caller, @Body() body: CreateRoleDto) {
    await this.requireAdmin(c, 'roles.create', { id: body.id });
    const role = {
      id: body.id,
      name: body.name.trim(),
      crewScoped: Boolean(body.crewScoped),
      allProjectsAllowed: Boolean(body.allProjectsAllowed),
      permissions: [...new Set(body.permissions ?? [])],
    };
    this.validate(role);
    if (await this.db.role.findUnique({ where: { id: role.id } })) throw new ConflictException(`role ${role.id} already exists`);
    await this.db.role.create({
      data: {
        id: role.id,
        name: role.name,
        description: body.description ?? '',
        crewScoped: role.crewScoped,
        allProjectsAllowed: role.allProjectsAllowed,
        permissions: { create: role.permissions.map((permission) => ({ permission })) },
      },
    });
    await this.access.allow(c, 'roles.create', { id: role.id, permissions: role.permissions });
    return this.list(c).then((r) => r.roles.find((x) => x.id === role.id));
  }

  @Patch(':id')
  async update(@CallerCtx() c: Caller, @Param('id') id: string, @Body() body: UpdateRoleDto) {
    await this.requireAdmin(c, 'roles.update', { id });
    const current = await this.db.role.findUnique({ where: { id }, include: roleInclude });
    if (!current) throw new NotFoundException(`role ${id} not found`);
    if (current.system) throw new BadRequestException(`the ${id} role is built in and always has every permission`);

    const before = toRoleShape(current);
    const next = {
      id,
      name: (body.name ?? current.name).trim(),
      crewScoped: body.crewScoped ?? current.crewScoped,
      allProjectsAllowed: body.allProjectsAllowed ?? current.allProjectsAllowed,
      permissions: body.permissions ? [...new Set(body.permissions)] : [...before.permissions],
    };
    this.validate(next);

    // Existing users must still be valid under the new settings.
    if (next.crewScoped && !current.crewScoped) {
      const noCrew = await this.db.user.count({ where: { role: id, crew: null } });
      if (noCrew) throw new BadRequestException(`${noCrew} user(s) with this role have no crew: give them one first`);
    }
    if (!next.allProjectsAllowed && current.allProjectsAllowed) {
      const all = await this.db.user.count({ where: { role: id, allProjects: true } });
      if (all) throw new BadRequestException(`${all} user(s) with this role have all projects: narrow them first`);
    }
    // Don't let an admin take away their own ability to manage roles.
    if (c.principal.role === id && !next.permissions.includes('users.manage')) {
      throw new BadRequestException('this would remove users.manage from your own role');
    }

    await this.db.$transaction([
      this.db.rolePermission.deleteMany({ where: { roleId: id } }),
      this.db.role.update({
        where: { id },
        data: {
          name: next.name,
          description: body.description,
          crewScoped: next.crewScoped,
          allProjectsAllowed: next.allProjectsAllowed,
          permissions: { create: next.permissions.map((permission) => ({ permission })) },
        },
      }),
    ]);
    const was = new Set(before.permissions);
    const now = new Set(next.permissions);
    await this.access.allow(c, 'roles.update', {
      id,
      granted: next.permissions.filter((x) => !was.has(x)),
      revoked: before.permissions.filter((x) => !now.has(x)),
      fields: Object.entries(body).filter(([k, v]) => v !== undefined && k !== 'permissions').map(([k]) => k),
    });
    return this.list(c).then((r) => r.roles.find((x) => x.id === id));
  }

  @Delete(':id')
  async remove(@CallerCtx() c: Caller, @Param('id') id: string) {
    await this.requireAdmin(c, 'roles.delete', { id });
    const role = await this.db.role.findUnique({ where: { id }, include: { _count: { select: { users: true } } } });
    if (!role) throw new NotFoundException(`role ${id} not found`);
    if (role.system) throw new BadRequestException(`the ${id} role is built in`);
    if (role._count.users) throw new ConflictException(`${role._count.users} user(s) still have this role`);
    await this.db.role.delete({ where: { id } });
    await this.access.allow(c, 'roles.delete', { id });
    return { deleted: id };
  }

  private validate(role: Omit<RoleShape, 'system'>) {
    try {
      validateRole(role);
    } catch (err) {
      if (err instanceof PolicyError) throw new BadRequestException(err.message);
      throw err;
    }
  }
}
