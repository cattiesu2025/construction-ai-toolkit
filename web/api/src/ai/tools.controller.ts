import { Body, Controller, ForbiddenException, Get, HttpCode, HttpException, Param, Post } from '@nestjs/common';
import { AuditService } from '../audit/audit.service';
import { CallerCtx, type Caller } from '../auth/access.service';
import {
  AccessDenied, allowedTools, authorizeTool, isAgentTool, resultSize, scopeResult, TOOL_SCOPE,
} from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';
import { AiClient, callerInfo } from './ai-client.service';

/**
 * Gateway for agent tools — what the MCP server and the Slack bot call.
 * Authorize → forward to the AI service → scope the result → audit.
 */
@Controller('tools')
export class ToolsController {
  constructor(
    private readonly db: PrismaService,
    private readonly ai: AiClient,
    private readonly audit: AuditService,
  ) {}

  /** The tools the caller may use, so clients can advertise only those. */
  @Get()
  list(@CallerCtx() c: Caller) {
    return { tools: allowedTools(c.principal) };
  }

  @Post(':name')
  @HttpCode(200)
  async call(@CallerCtx() c: Caller, @Param('name') name: string, @Body() body: Record<string, unknown>) {
    const args = body ?? {};
    const base = { surface: c.surface, principal: c.principal, action: 'tool', target: name, args };

    try {
      const task = isAgentTool(name) && TOOL_SCOPE[name] === 'task' && typeof args.task_id === 'string'
        ? await this.db.task.findUnique({
            where: { taskId: args.task_id },
            select: { projectId: true, assignedCrew: true },
          })
        : undefined;
      authorizeTool(c.principal, name, args, task);
    } catch (err) {
      if (!(err instanceof AccessDenied)) throw err;
      await this.audit.record({ ...base, decision: 'deny', reason: err.message });
      throw new ForbiddenException(err.message);
    }

    const start = performance.now();
    try {
      const result = scopeResult(c.principal, name, await this.ai.callTool(name, args, callerInfo(c.principal, c.surface)));
      await this.audit.record({ ...base, decision: 'allow', durationMs: performance.now() - start,
        resultSize: resultSize(result) });
      return result;
    } catch (err) {
      await this.audit.record({ ...base, decision: 'error', durationMs: performance.now() - start,
        reason: err instanceof HttpException ? err.message : String(err) });
      throw err;
    }
  }
}
