import { ForbiddenException, Injectable } from '@nestjs/common';
import { AuditService } from '../audit/audit.service';
import type { Principal } from '../domain/policy';

/** Turns a policy decision into a 403 and records the denial in the audit log. */
@Injectable()
export class AccessService {
  constructor(private readonly audit: AuditService) {}

  async require(
    allowed: boolean,
    principal: Principal,
    target: string,
    args: Record<string, unknown>,
    reason: string,
  ): Promise<void> {
    if (allowed) return;
    await this.audit.record(principal, target, args, 'deny', reason);
    throw new ForbiddenException(reason);
  }
}
