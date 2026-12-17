import { resolve } from 'node:path';
import { fromIsoDate } from './domain/schedule';

/** Repo root: web/api/{src,dist}/.. /.. /.. */
export const REPO_ROOT = resolve(__dirname, '..', '..', '..');

export const appConfig = () => ({
  port: Number(process.env.PORT ?? 3001),
  jwtSecret: process.env.JWT_SECRET ?? '',
  usersFile: resolve(process.env.USERS_FILE ?? resolve(REPO_ROOT, 'config', 'users.json')),
  auditFile: process.env.AUDIT_LOG_FILE === '-'
    ? '-'
    : resolve(process.env.AUDIT_LOG_FILE ?? resolve(REPO_ROOT, 'logs', 'audit.jsonl')),
  devLogin: process.env.WEB_DEV_LOGIN === 'true',
  asOfDate: process.env.AS_OF_DATE ?? null,
});

/** "Today" for schedule maths: AS_OF_DATE when set (the sample data is a 2024 snapshot). */
export function asOf(): Date {
  const fixed = process.env.AS_OF_DATE;
  return fixed ? fromIsoDate(fixed) : fromIsoDate(new Date().toISOString().slice(0, 10));
}
