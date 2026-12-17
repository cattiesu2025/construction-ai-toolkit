import {
  BadGatewayException, BadRequestException, Injectable, Logger, NotFoundException, ServiceUnavailableException,
} from '@nestjs/common';
import { appConfig } from '../config';
import type { Principal } from '../domain/policy';

/** Who the AI service is computing for: logged and used in wording, never for access decisions. */
export interface CallerInfo {
  user_id: string;
  role: string;
  crew: string | null;
  surface: string;
}

export function callerInfo(p: Principal, surface: string): CallerInfo {
  return { user_id: p.userId, role: p.role, crew: p.crew, surface };
}

/**
 * HTTP client for the Python AI service. Only this service calls it, after
 * authorization; the AI service trusts the caller field because only a holder
 * of AI_SERVICE_TOKEN can reach it.
 */
@Injectable()
export class AiClient {
  private readonly cfg = appConfig();
  private readonly log = new Logger('ai-client');

  callTool(tool: string, args: Record<string, unknown>, caller: CallerInfo): Promise<unknown> {
    return this.post(`/tools/${encodeURIComponent(tool)}`, { args, caller }, 60_000);
  }

  insights(projectId: string, caller: CallerInfo): Promise<unknown> {
    return this.post(`/insights/${encodeURIComponent(projectId)}`, { caller }, 60_000);
  }

  private async post(path: string, body: unknown, timeoutMs: number): Promise<unknown> {
    let res: Response;
    try {
      res = await fetch(this.cfg.aiServiceUrl + path, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'x-service-token': this.cfg.aiServiceToken },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (err) {
      this.log.error(`AI service unreachable at ${this.cfg.aiServiceUrl}: ${(err as Error).message}`);
      throw new ServiceUnavailableException('AI service unavailable');
    }
    const data = (await res.json().catch(() => null)) as { detail?: unknown } | null;
    if (res.ok) return data;
    const detail = typeof data?.detail === 'string' ? data.detail : res.statusText;
    if (res.status === 404) throw new NotFoundException(detail);
    if (res.status === 400 || res.status === 422) throw new BadRequestException(detail);
    this.log.error(`AI service ${path} → ${res.status}: ${detail}`);
    throw new BadGatewayException('AI service error');
  }
}
