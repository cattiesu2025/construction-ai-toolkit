import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { APP_GUARD } from '@nestjs/core';
import { JwtModule } from '@nestjs/jwt';
import { AiClient } from './ai/ai-client.service';
import { ToolsController } from './ai/tools.controller';
import { AuditModule } from './audit/audit.service';
import { AccessService } from './auth/access.service';
import { AuthController } from './auth/auth.controller';
import { AuthGuard } from './auth/auth.guard';
import { UsersService } from './auth/users.service';
import { appConfig } from './config';
import { InternalController } from './internal/internal.controller';
import { PrismaModule } from './prisma/prisma.service';
import { ProjectsController } from './projects/projects.controller';
import { TasksController } from './tasks/tasks.controller';
import { RolesController } from './users/roles.controller';
import { UsersController } from './users/users.controller';

@Module({
  imports: [
    ConfigModule.forRoot({ isGlobal: true, load: [appConfig] }),
    JwtModule.registerAsync({
      global: true,
      useFactory: () => {
        const secret = appConfig().jwtSecret;
        if (!secret) throw new Error('JWT_SECRET is not set (see web/api/.env.example)');
        return { secret, signOptions: { expiresIn: '8h' } };
      },
    }),
    PrismaModule,
    AuditModule,
  ],
  controllers: [
    AuthController, ProjectsController, TasksController, UsersController, RolesController, ToolsController, InternalController,
  ],
  providers: [UsersService, AccessService, AiClient, { provide: APP_GUARD, useClass: AuthGuard }],
})
export class AppModule {}
