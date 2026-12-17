import { Global, Injectable, Module } from '@nestjs/common';
import { appendFile, mkdir, readFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { appConfig } from '../config';
import type { Principal } from '../domain/policy';

export interface AuditEvent {
  ts: string;
  surface: string;
  user_id: string | null;
  role: string | null;
  action: string;
  target: string;
  args: Record<string, unknown>;
  decision: 'allow' | 'deny' | 'error';
  reason: string | null;
  duration_ms: number | null;
  result_size: number | null;
}

/**
 * Appends to the same JSONL audit trail as core_tools.audit, in the same
 * format, with surface "web" — one log for every surface.
 */
@Injectable()
export class AuditService {
  private readonly file = appConfig().auditFile;

  async record(
    principal: Principal | null,
    target: string,
    args: Record<string, unknown>,
    decision: AuditEvent['decision'],
    reason: string | null = null,
  ): Promise<void> {
    const event: AuditEvent = {
      ts: new Date().toISOString(),
      surface: 'web',
      user_id: principal?.userId ?? null,
      role: principal?.role ?? null,
      action: 'web',
      target,
      args,
      decision,
      reason,
      duration_ms: null,
      result_size: null,
    };
    const line = JSON.stringify(event);
    if (this.file === '-') {
      process.stderr.write(line + '\n');
      return;
    }
    try {
      await mkdir(dirname(this.file), { recursive: true });
      await appendFile(this.file, line + '\n');
    } catch (err) {
      // Auditing must not take the request down; surface the problem in the logs.
      console.error('audit write failed', err);
    }
  }

  /** Most recent events first. */
  async recent(limit: number): Promise<AuditEvent[]> {
    if (this.file === '-') return [];
    let text: string;
    try {
      text = await readFile(this.file, 'utf8');
    } catch {
      return [];
    }
    const lines = text.trimEnd().split('\n').filter(Boolean);
    return lines
      .slice(-limit)
      .reverse()
      .flatMap((l) => {
        try {
          return [JSON.parse(l) as AuditEvent];
        } catch {
          return [];
        }
      });
  }
}

@Global()
@Module({ providers: [AuditService], exports: [AuditService] })
export class AuditModule {}
