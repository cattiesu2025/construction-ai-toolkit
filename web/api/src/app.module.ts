import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { APP_GUARD } from '@nestjs/core';
import { JwtModule } from '@nestjs/jwt';
import { AuditModule } from './audit/audit.service';
import { AccessService } from './auth/access.service';
import { AuthController } from './auth/auth.controller';
import { AuthGuard } from './auth/auth.guard';
import { UserDirectory } from './auth/user-directory.service';
import { appConfig } from './config';
import { PrismaModule } from './prisma/prisma.service';
import { ProjectsController } from './projects/projects.controller';
import { TasksController } from './tasks/tasks.controller';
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
  controllers: [AuthController, ProjectsController, TasksController, UsersController],
  providers: [UserDirectory, AccessService, { provide: APP_GUARD, useClass: AuthGuard }],
})
export class AppModule {}
