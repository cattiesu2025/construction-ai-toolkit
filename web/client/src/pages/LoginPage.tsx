import { useQuery } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { useAuth } from '../lib/auth';

export default function LoginPage() {
  const { signIn } = useAuth();
  const nav = useNavigate();
  const { data: meta } = useQuery({ queryKey: ['meta'], queryFn: api.meta, staleTime: Infinity });
  const { data: devUsers = [] } = useQuery({ queryKey: ['dev-users'], queryFn: api.devUsers, enabled: Boolean(meta?.devLogin) });
  const [userId, setUserId] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function go(id: string, key?: string) {
    setBusy(true);
    setError(null);
    try {
      await signIn(id, key);
      nav('/');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void go(userId.trim(), apiKey.trim());
  }

  return (
    <div className="min-h-screen grid place-items-center p-6">
      <div className="w-full max-w-md">
        <div className="flex items-center gap-2 mb-6">
          <span className="h-3.5 w-3.5 bg-hivis rotate-45" aria-hidden />
          <h1 className="text-2xl font-semibold tracking-tight">Site Control</h1>
        </div>
        <form onSubmit={submit} className="card p-6 space-y-4">
          <p className="text-sm text-stone-600">
            Sign in with your user id and the API key issued by <span className="mono">construction-mcp-keygen</span> —
            the same identity the MCP server and Slack bot use.
          </p>
          <div>
            <label className="label" htmlFor="uid">User id</label>
            <input id="uid" className="input" value={userId} onChange={(e) => setUserId(e.target.value)} autoComplete="username" />
          </div>
          <div>
            <label className="label" htmlFor="key">API key</label>
            <input id="key" type="password" className="input" value={apiKey} onChange={(e) => setApiKey(e.target.value)} autoComplete="current-password" />
          </div>
          {error && <p className="text-sm text-bad">{error}</p>}
          <button className="btn btn-primary w-full justify-center" disabled={busy || !userId}>Sign in</button>
        </form>

        {meta?.devLogin && devUsers.length > 0 && (
          <div className="mt-6">
            <div className="label">Local demo — sign in as</div>
            <div className="card divide-y divide-line">
              {devUsers.map((u) => (
                <button key={u.id} onClick={() => go(u.id)} disabled={busy}
                  className="w-full flex items-center justify-between px-4 py-2.5 text-left hover:bg-stone-50">
                  <span>
                    <span className="font-medium">{u.name}</span>
                    <span className="mono text-stone-500 ml-2">{u.id}</span>
                  </span>
                  <RoleBadge role={u.role} />
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function RoleBadge({ role }: { role: string }) {
  const cls = role === 'admin' ? 'bg-ink text-white' : role === 'pm' ? 'bg-hivis/15 text-hivis' : 'bg-stone-200 text-stone-700';
  return <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${cls}`}>{role}</span>;
}
