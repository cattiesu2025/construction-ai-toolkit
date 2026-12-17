import { Injectable } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import type { Principal } from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';
import { generateApiKey, hashApiKey } from './api-keys';

const withProjects = { projects: { select: { projectId: true } } } satisfies Prisma.UserInclude;
type UserRow = Prisma.UserGetPayload<{ include: typeof withProjects }>;

export function toPrincipal(u: UserRow): Principal {
  return {
    userId: u.id,
    name: u.name,
    role: u.role,
    projects: u.allProjects ? 'all' : new Set(u.projects.map((p) => p.projectId)),
    crew: u.crew,
  };
}

/** Identity lookups. Every lookup ignores disabled users (fail closed). */
@Injectable()
export class UsersService {
  constructor(private readonly db: PrismaService) {}

  async byId(id: string): Promise<Principal | null> {
    const u = await this.db.user.findFirst({ where: { id, disabled: false }, include: withProjects });
    return u ? toPrincipal(u) : null;
  }

  async bySlackId(slackId: string): Promise<Principal | null> {
    const u = await this.db.user.findFirst({ where: { slackId, disabled: false }, include: withProjects });
    return u ? toPrincipal(u) : null;
  }

  /** Owner of an active API key. Looked up by hash: the key itself is never stored. */
  async byApiKey(key: string): Promise<Principal | null> {
    const row = await this.db.apiKey.findUnique({
      where: { keyHash: hashApiKey(key) },
      include: { user: { include: withProjects } },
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
