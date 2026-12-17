import { Injectable } from '@nestjs/common';
import { createHash, timingSafeEqual } from 'node:crypto';
import { readFileSync, renameSync, statSync, writeFileSync } from 'node:fs';
import { appConfig } from '../config';
import { parseUser, PolicyError, type Principal, type UserEntry } from '../domain/policy';

interface UsersFile {
  users: UserEntry[];
  [extra: string]: unknown;
}

/**
 * config/users.json, shared with core_tools.authz.UserDirectory.
 *
 * Re-read whenever the file changes on disk, so edits made by the Python
 * keygen CLI show up here, and edits made here show up there (the Python
 * side also reloads on mtime). Writes are atomic (temp file + rename) and
 * keep fields this surface does not manage (slack_id, api_key_sha256, ...).
 */
@Injectable()
export class UserDirectory {
  private readonly path = appConfig().usersFile;
  private mtimeMs = -1;
  private data: UsersFile = { users: [] };

  private load(): UsersFile {
    const { mtimeMs } = statSync(this.path);
    if (mtimeMs !== this.mtimeMs) {
      const parsed = JSON.parse(readFileSync(this.path, 'utf8')) as UsersFile;
      validateAll(parsed.users);
      this.data = parsed;
      this.mtimeMs = mtimeMs;
    }
    return this.data;
  }

  entries(): UserEntry[] {
    return this.load().users;
  }

  /** Enabled user by id, or null. */
  principal(userId: string): Principal | null {
    const entry = this.entries().find((u) => u.id === userId && !u.disabled);
    return entry ? parseUser(entry) : null;
  }

  /** Enabled user owning this API key (keys are stored as SHA-256 only). */
  byApiKey(userId: string, apiKey: string): Principal | null {
    const entry = this.entries().find((u) => u.id === userId && !u.disabled);
    if (!entry || !apiKey) return null;
    const digest = Buffer.from(createHash('sha256').update(apiKey).digest('hex'));
    let ok = false;
    for (const stored of entry.api_key_sha256 ?? []) {
      const s = Buffer.from(stored);
      if (s.length === digest.length && timingSafeEqual(s, digest)) ok = true;
    }
    return ok ? parseUser(entry) : null;
  }

  /** Apply `change` to a copy of the user list, validate it, then write it. */
  update(change: (users: UserEntry[]) => void): UserEntry[] {
    const current = this.load();
    const next: UsersFile = structuredClone(current);
    change(next.users);
    validateAll(next.users);
    const tmp = `${this.path}.tmp-${process.pid}`;
    writeFileSync(tmp, JSON.stringify(next, null, 2) + '\n');
    renameSync(tmp, this.path);
    this.mtimeMs = -1; // force a re-read next time
    return this.entries();
  }
}

function validateAll(users: UserEntry[]): void {
  const ids = new Set<string>();
  for (const u of users) {
    parseUser(u);
    if (ids.has(u.id)) throw new PolicyError(`Duplicate user id ${u.id}`);
    ids.add(u.id);
  }
}
