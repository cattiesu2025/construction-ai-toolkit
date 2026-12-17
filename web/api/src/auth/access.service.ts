import { createParamDecorator, ExecutionContext, ForbiddenException, Injectable } from '@nestjs/common';
import { AuditService } from '../audit/audit.service';
import type { Principal } from '../domain/policy';
import type { AuthedRequest, Surface } from './auth.guard';

/** Who is calling and through which surface. */
export interface Caller {
  principal: Principal;
  surface: Surface;
}

export const CallerCtx = createParamDecorator((_: unknown, ctx: ExecutionContext): Caller => {
  const req = ctx.switchToHttp().getRequest<AuthedRequest>();
  return { principal: req.principal!, surface: req.surface ?? 'web' };
});

/** Turns a policy decision into an audited allow, or an audited 403. */
@Injectable()
export class AccessService {
  constructor(private readonly audit: AuditService) {}

  async require(allowed: boolean, c: Caller, target: string, args: Record<string, unknown>, reason: string) {
    if (allowed) return;
    await this.deny(c, target, args, reason);
    throw new ForbiddenException(reason);
  }

  deny(c: Caller, target: string, args: Record<string, unknown>, reason: string) {
    return this.audit.record({ surface: c.surface, principal: c.principal, action: 'web', target, args,
      decision: 'deny', reason });
  }

  allow(c: Caller, target: string, args: Record<string, unknown>) {
    return this.audit.record({ surface: c.surface, principal: c.principal, action: 'web', target, args,
      decision: 'allow' });
  }
}
