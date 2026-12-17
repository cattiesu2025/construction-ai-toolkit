import { Injectable } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { principalFor, type Principal, type RoleShape } from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';
import { generateApiKey, hashApiKey } from './api-keys';

/** A role row with its permissions, as the policy reads it. */
export const roleInclude = { permissions: { select: { permission: true } } } satisfies Prisma.RoleInclude;
type RoleRow = Prisma.RoleGetPayload<{ include: typeof roleInclude }>;

export function toRoleShape(r: RoleRow): RoleShape {
  return {
    id: r.id,
    name: r.name,
    crewScoped: r.crewScoped,
    allProjectsAllowed: r.allProjectsAllowed,
    system: r.system,
    permissions: r.permissions.map((x) => x.permission).sort(),
  };
}

const withScope = {
  projects: { select: { projectId: true } },
  roleRef: { include: roleInclude },
} satisfies Prisma.UserInclude;
type UserRow = Prisma.UserGetPayload<{ include: typeof withScope }>;

export function toPrincipal(u: UserRow): Principal {
  return principalFor({ ...u, projects: u.projects.map((p) => p.projectId) }, toRoleShape(u.roleRef));
}

/** Identity lookups. Every lookup ignores disabled users (fail closed). */
@Injectable()
export class UsersService {
  constructor(private readonly db: PrismaService) {}

  async byId(id: string): Promise<Principal | null> {
    const u = await this.db.user.findFirst({ where: { id, disabled: false }, include: withScope });
    return u ? toPrincipal(u) : null;
  }

  async bySlackId(slackId: string): Promise<Principal | null> {
    const u = await this.db.user.findFirst({ where: { slackId, disabled: false }, include: withScope });
    return u ? toPrincipal(u) : null;
  }

  /** Owner of an active API key. Looked up by hash: the key itself is never stored. */
  async byApiKey(key: string): Promise<Principal | null> {
    const row = await this.db.apiKey.findUnique({
      where: { keyHash: hashApiKey(key) },
      include: { user: { include: withScope } },
    });
    if (!row || row.revokedAt || row.user.disabled) return null;
    await this.db.apiKey.update({ where: { id: row.id }, data: { lastUsedAt: new Date() } });
    return toPrincipal(row.user);
  }

  /** Issue a key; the plaintext is returned once and never stored. */
  async issueApiKey(userId: string, label: string | null): Promise<{ id: number; key: string }> {
    const key = generateApiKey();
    const row = await this.db.apiKey.create({ data: { userId, keyHash: hashApiKey(key), label } });
    return { id: row.id, key };
  }
}
