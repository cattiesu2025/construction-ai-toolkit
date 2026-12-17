import {
  CanActivate, createParamDecorator, ExecutionContext, ForbiddenException, Injectable, SetMetadata,
  UnauthorizedException,
} from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import { JwtService } from '@nestjs/jwt';
import type { Request } from 'express';
import { AuditService } from '../audit/audit.service';
import { appConfig } from '../config';
import type { Principal } from '../domain/policy';
import { API_KEY_PREFIX, secretEquals } from './api-keys';
import { UsersService } from './users.service';

/** No caller needed (login page, health). */
export const Public = () => SetMetadata('access', 'public');
/** Service-to-service only: the AI service reading project data. */
export const Internal = () => SetMetadata('access', 'internal');

export type Surface = 'web' | 'mcp' | 'slack' | 'api';

export type AuthedRequest = Request & { principal?: Principal; surface?: Surface };

const ON_BEHALF_OF = 'x-on-behalf-of';

/**
 * Global guard. One endpoint family, four kinds of caller:
 *
 *   Bearer <JWT>                      web client          → user (surface web)
 *   Bearer cat_…                      personal API key    → user (surface mcp / api)
 *   Bearer <SLACK_BOT_SERVICE_TOKEN>  Slack bot, with     → the user owning that Slack id
 *     X-On-Behalf-Of: slack:<id>                           (surface slack)
 *   Bearer <INTERNAL_API_TOKEN>       AI service          → @Internal() routes only
 *
 * Users are re-read on every request, so a role change or a disabled account
 * takes effect immediately rather than when a token expires.
 */
@Injectable()
export class AuthGuard implements CanActivate {
  private readonly cfg = appConfig();

  constructor(
    private readonly jwt: JwtService,
    private readonly users: UsersService,
    private readonly audit: AuditService,
    private readonly reflector: Reflector,
  ) {}

  async canActivate(ctx: ExecutionContext): Promise<boolean> {
    const access = this.reflector.getAllAndOverride<string>('access', [ctx.getHandler(), ctx.getClass()]);
    if (access === 'public') return true;

    const req = ctx.switchToHttp().getRequest<AuthedRequest>();
    const [scheme, token] = (req.headers.authorization ?? '').split(' ');
    if (scheme !== 'Bearer' || !token) throw new UnauthorizedException();

    const isInternal = secretEquals(token, this.cfg.internalApiToken);
    if (access === 'internal') {
      if (!isInternal) throw new ForbiddenException('service token required');
      return true;
    }
    if (isInternal) throw new ForbiddenException('service token is for /internal only');

    if (secretEquals(token, this.cfg.slackBotToken)) {
      const onBehalf = String(req.headers[ON_BEHALF_OF] ?? '');
      const slackId = onBehalf.startsWith('slack:') ? onBehalf.slice(6) : '';
      const principal = slackId ? await this.users.bySlackId(slackId) : null;
      if (!principal) {
        await this.audit.record({ surface: 'slack', principal: null, action: 'auth', target: 'slack',
          args: { slack_id: slackId }, decision: 'deny', reason: 'unknown slack user' });
        throw new UnauthorizedException('unknown slack user');
      }
      return this.attach(req, principal, 'slack');
    }

    if (token.startsWith(API_KEY_PREFIX)) {
      const principal = await this.users.byApiKey(token);
      const surface: Surface = req.headers['x-surface'] === 'mcp' ? 'mcp' : 'api';
      if (!principal) {
        await this.audit.record({ surface, principal: null, action: 'auth', target: 'api_key',
          args: {}, decision: 'deny', reason: 'invalid api key' });
        throw new UnauthorizedException('invalid api key');
      }
      return this.attach(req, principal, surface);
    }

    let sub: string;
    try {
      ({ sub } = await this.jwt.verifyAsync<{ sub: string }>(token));
    } catch {
      throw new UnauthorizedException();
    }
    const principal = await this.users.byId(sub);
    if (!principal) throw new UnauthorizedException('user disabled or removed');
    return this.attach(req, principal, 'web');
  }

  private attach(req: AuthedRequest, principal: Principal, surface: Surface): true {
    req.principal = principal;
    req.surface = surface;
    return true;
  }
}

export const CurrentUser = createParamDecorator(
  (_: unknown, ctx: ExecutionContext): Principal => ctx.switchToHttp().getRequest<AuthedRequest>().principal!,
);

export const CurrentSurface = createParamDecorator(
  (_: unknown, ctx: ExecutionContext): Surface => ctx.switchToHttp().getRequest<AuthedRequest>().surface ?? 'web',
);
