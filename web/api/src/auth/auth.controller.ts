import { Body, Controller, Get, Post, UnauthorizedException } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { IsString } from 'class-validator';
import { AuditService } from '../audit/audit.service';
import { appConfig } from '../config';
import {
  AGENT_TOOLS, allowedTools, ROLE_TOOLS, ROLE_WEB_ACTIONS, ROLES, WEB_ACTIONS, type Principal,
} from '../domain/policy';
import { PrismaService } from '../prisma/prisma.service';
import { CallerCtx, type Caller } from './access.service';
import { API_KEY_PREFIX } from './api-keys';
import { Public } from './auth.guard';
import { UsersService } from './users.service';

class LoginDto {
  @IsString() userId: string;
}

class ApiKeyLoginDto {
  @IsString() apiKey: string;
}

/** What a client needs to know about the caller: identity, scope, and what it may do. */
export function principalView(p: Principal) {
  return {
    userId: p.userId,
    name: p.name,
    role: p.role,
    projects: p.projects === 'all' ? '*' : [...p.projects].sort(),
    crew: p.crew,
    actions: [...ROLE_WEB_ACTIONS[p.role]],
    agentTools: allowedTools(p),
  };
}

@Controller()
export class AuthController {
  private readonly cfg = appConfig();

  constructor(
    private readonly users: UsersService,
    private readonly db: PrismaService,
    private readonly jwt: JwtService,
    private readonly audit: AuditService,
  ) {}

  @Public()
  @Get('health')
  health() {
    return { ok: true };
  }

  /** Static facts the client needs before login. */
  @Public()
  @Get('meta')
  meta() {
    return {
      asOfDate: this.cfg.asOfDate,
      devLogin: this.cfg.devLogin,
      roles: ROLES,
      webActions: WEB_ACTIONS,
      agentTools: AGENT_TOOLS,
      matrix: Object.fromEntries(
        ROLES.map((r) => [r, { web: [...ROLE_WEB_ACTIONS[r]], agent: [...ROLE_TOOLS[r]] }]),
      ),
    };
  }

  /** Local demo only: lets the login page offer a user picker. */
  @Public()
  @Get('auth/dev-users')
  async devUsers() {
    if (!this.cfg.devLogin) return [];
    return this.db.user.findMany({
      where: { disabled: false },
      select: { id: true, name: true, role: true },
      orderBy: { id: 'asc' },
    });
  }

  /** Demo sign-in by user id; disabled unless WEB_DEV_LOGIN=true. */
  @Public()
  @Post('auth/dev-login')
  async devLogin(@Body() body: LoginDto) {
    const principal = this.cfg.devLogin ? await this.users.byId(body.userId) : null;
    return this.issue(principal, { user_id: body.userId }, 'dev login');
  }

  /** Sign in with a personal API key (the same key MCP clients use). */
  @Public()
  @Post('auth/login')
  async login(@Body() body: ApiKeyLoginDto) {
    const principal = body.apiKey.startsWith(API_KEY_PREFIX) ? await this.users.byApiKey(body.apiKey) : null;
    return this.issue(principal, {}, 'api key');
  }

  @Get('auth/me')
  me(@CallerCtx() c: Caller) {
    return { ...principalView(c.principal), surface: c.surface };
  }

  private async issue(principal: Principal | null, args: Record<string, unknown>, how: string) {
    if (!principal) {
      await this.audit.record({ surface: 'web', principal: null, action: 'auth', target: 'login', args,
        decision: 'deny', reason: `bad credentials (${how})` });
      throw new UnauthorizedException('Unknown user or invalid API key');
    }
    await this.audit.record({ surface: 'web', principal, action: 'auth', target: 'login', args: {},
      decision: 'allow', reason: how });
    const token = await this.jwt.signAsync({ sub: principal.userId });
    return { token, user: principalView(principal) };
  }
}
