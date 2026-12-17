import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';

/** Personal API keys look like cat_<43 url-safe chars>; only the SHA-256 is stored. */
export const API_KEY_PREFIX = 'cat_';

export function generateApiKey(): string {
  return API_KEY_PREFIX + randomBytes(32).toString('base64url');
}

export function hashApiKey(key: string): string {
  return createHash('sha256').update(key).digest('hex');
}

/** Constant-time comparison of two secrets (false when either is empty). */
export function secretEquals(a: string, b: string): boolean {
  if (!a || !b) return false;
  const x = Buffer.from(a);
  const y = Buffer.from(b);
  return x.length === y.length && timingSafeEqual(x, y);
}
