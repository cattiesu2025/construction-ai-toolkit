import { Body, Controller, Get, Post, UnauthorizedException } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { IsOptional, IsString } from 'class-validator';
import { AuditService } from '../audit/audit.service';
import { appConfig } from '../config';
import {
  AGENT_TOOLS, ROLE_AGENT_TOOLS, ROLE_WEB_ACTIONS, ROLES, WEB_ACTIONS, type Principal,
} from '../domain/policy';
import { CurrentUser, Public } from './auth.guard';
import { UserDirectory } from './user-directory.service';

class LoginDto {
  @IsString() userId: string;
  @IsOptional() @IsString() apiKey?: string;
}

export function principalView(p: Principal) {
  return {
    userId: p.userId,
    name: p.name,
    role: p.role,
    projects: p.projects === '*' ? '*' : [...p.projects].sort(),
    crew: p.crew,
    actions: [...ROLE_WEB_ACTIONS[p.role]],
  };
}

@Controller()
export class AuthController {
  private readonly cfg = appConfig();

  constructor(
    private readonly users: UserDirectory,
    private readonly jwt: JwtService,
    private readonly audit: AuditService,
  ) {}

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
        ROLES.map((r) => [r, { web: [...ROLE_WEB_ACTIONS[r]], agent: [...ROLE_AGENT_TOOLS[r]] }]),
      ),
    };
  }

  /** Local demo only: lets the login page offer a user picker. */
  @Public()
  @Get('auth/dev-users')
  devUsers() {
    if (!this.cfg.devLogin) return [];
    return this.users
      .entries()
      .filter((u) => !u.disabled)
      .map((u) => ({ id: u.id, name: u.name ?? u.id, role: u.role }));
  }

  @Public()
  @Post('auth/login')
  async login(@Body() body: LoginDto) {
    const principal = this.cfg.devLogin && !body.apiKey
      ? this.users.principal(body.userId)
      : this.users.byApiKey(body.userId, body.apiKey ?? '');
    if (!principal) {
      await this.audit.record(null, 'auth.login', { user_id: body.userId }, 'deny', 'bad credentials');
      throw new UnauthorizedException('Unknown user or wrong API key');
    }
    await this.audit.record(principal, 'auth.login', {}, 'allow');
    const token = await this.jwt.signAsync({ sub: principal.userId });
    return { token, user: principalView(principal) };
  }

  @Get('auth/me')
  me(@CurrentUser() p: Principal) {
    return principalView(p);
  }
}
