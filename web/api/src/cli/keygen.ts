/**
 * Issue a personal API key from the command line (replaces construction-mcp-keygen).
 *
 *   npm run keygen --workspace api -- <user_id> [label]
 *
 * The plaintext is printed once; only its SHA-256 is stored.
 */
import { PrismaClient } from '@prisma/client';
import { generateApiKey, hashApiKey } from '../auth/api-keys';

async function main() {
  const [userId, label] = process.argv.slice(2);
  if (!userId) {
    console.error('usage: npm run keygen -- <user_id> [label]');
    process.exit(2);
  }
  const db = new PrismaClient();
  try {
    const user = await db.user.findUnique({ where: { id: userId } });
    if (!user) {
      console.error(`Unknown user id '${userId}'`);
      process.exit(1);
    }
    const key = generateApiKey();
    await db.apiKey.create({ data: { userId, keyHash: hashApiKey(key), label: label ?? 'cli' } });
    console.log(`API key for ${userId} (store it now; only its hash is saved):`);
    console.log(key);
  } finally {
    await db.$disconnect();
  }
}

void main();
