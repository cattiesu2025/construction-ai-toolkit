import { Global, Injectable, Logger, Module } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import type { Principal } from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';

export interface AuditInput {
  surface: string;
  principal: Principal | null;
  /** "tool" | "web" | "auth" | "resource" | "prompt" */
  action: string;
  target: string;
  args: Record<string, unknown>;
  decision: 'allow' | 'deny' | 'error';
  reason?: string | null;
  durationMs?: number | null;
  resultSize?: number | null;
}

/**
 * Append-only trail of every authorization decision, for every surface —
 * the web client, the MCP server and the Slack bot all come through here.
 */
@Injectable()
export class AuditService {
  private readonly log = new Logger('audit');

  constructor(private readonly db: PrismaService) {}

  async record(e: AuditInput): Promise<void> {
    try {
      await this.db.auditEvent.create({
        data: {
          surface: e.surface,
          userId: e.principal?.userId ?? null,
          role: e.principal?.role ?? null,
          action: e.action,
          target: e.target,
          args: e.args as Prisma.InputJsonValue,
          decision: e.decision,
          reason: e.reason ?? null,
          durationMs: e.durationMs == null ? null : Math.round(e.durationMs * 10) / 10,
          resultSize: e.resultSize ?? null,
        },
      });
    } catch (err) {
      // Auditing must not take the request down; surface the failure in the logs.
      this.log.error(`audit write failed: ${(err as Error).message}`);
    }
  }

  /** Most recent first. */
  async recent(limit: number, filter: { surface?: string; decision?: string } = {}) {
    const rows = await this.db.auditEvent.findMany({
      where: {
        ...(filter.surface ? { surface: filter.surface } : {}),
        ...(filter.decision ? { decision: filter.decision } : {}),
      },
      orderBy: { id: 'desc' },
      take: limit,
    });
    return rows.map((r) => ({
      id: Number(r.id),
      ts: r.ts.toISOString(),
      surface: r.surface,
      user_id: r.userId,
      role: r.role,
      action: r.action,
      target: r.target,
      args: r.args,
      decision: r.decision,
      reason: r.reason,
      duration_ms: r.durationMs,
      result_size: r.resultSize,
    }));
  }
}

@Global()
@Module({ providers: [AuditService], exports: [AuditService] })
export class AuditModule {}
