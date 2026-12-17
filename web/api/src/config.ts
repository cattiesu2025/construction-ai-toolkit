import { resolve } from 'node:path';
import { fromIsoDate } from './domain/schedule';

/** Repo root: web/api/{src,dist}/.. /.. /.. */
export const REPO_ROOT = resolve(__dirname, '..', '..', '..');

export const appConfig = () => ({
  port: Number(process.env.PORT ?? 3001),
  jwtSecret: process.env.JWT_SECRET ?? '',
  devLogin: process.env.WEB_DEV_LOGIN === 'true',
  asOfDate: process.env.AS_OF_DATE ?? null,
  /** Where the Python AI service listens, and the token this service presents to it. */
  aiServiceUrl: (process.env.AI_SERVICE_URL ?? 'http://localhost:8100').replace(/\/$/, ''),
  aiServiceToken: process.env.AI_SERVICE_TOKEN ?? '',
  /** Token the AI service presents to /api/internal. */
  internalApiToken: process.env.INTERNAL_API_TOKEN ?? '',
  /** Token the Slack bot presents to act for a Slack user. */
  slackBotToken: process.env.SLACK_BOT_SERVICE_TOKEN ?? '',
});

/** "Today" for schedule maths: AS_OF_DATE when set (the sample data is a 2024 snapshot). */
export function asOf(): Date {
  const fixed = process.env.AS_OF_DATE;
  return fixed ? fromIsoDate(fixed) : fromIsoDate(new Date().toISOString().slice(0, 10));
}
