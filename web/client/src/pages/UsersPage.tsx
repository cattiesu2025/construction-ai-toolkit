import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { api, type ApiKeyRow, type Role, type UserRow } from '../lib/api';
import { useAuth } from '../lib/auth';
import { Page } from './DashboardPage';
import { RoleBadge } from './LoginPage';

export default function UsersPage() {
  const { me } = useAuth();
  const { data, error } = useQuery({ queryKey: ['users'], queryFn: api.users });
  const { data: meta } = useQuery({ queryKey: ['meta'], queryFn: api.meta, staleTime: Infinity });
  const [editing, setEditing] = useState<UserRow | 'new' | null>(null);

  return (
    <Page>
      <header className="mb-6 flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Permissions</h1>
          <p className="text-sm text-stone-500 max-w-2xl">
            Users, roles, project scope and API keys live in the app database. The app service checks them on every
            request — from this site, the Slack bot and the MCP server alike — so changes apply straight away.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setEditing('new')}>+ Add user</button>
      </header>

      {error && <p className="text-bad">{(error as Error).message}</p>}

      <div className="card overflow-hidden mb-8">
        <table className="w-full text-sm">
          <thead className="text-left text-xs uppercase tracking-wide text-stone-500 border-b border-line">
            <tr>{['User', 'Role', 'Projects', 'Crew', 'Sign-in', ''].map((h) => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-line/70">
            {data?.users.map((u) => (
              <tr key={u.id} className={u.disabled ? 'opacity-50' : ''}>
                <td className="px-4 py-2.5">
                  <div className="font-medium">{u.name}{u.id === me?.userId && <span className="text-xs text-stone-500"> (you)</span>}</div>
                  <div className="mono text-stone-500">{u.id}</div>
                </td>
                <td className="px-4 py-2.5"><RoleBadge role={u.role} />{u.disabled && <span className="ml-2 text-xs text-bad">disabled</span>}</td>
                <td className="px-4 py-2.5">
                  {u.projects === '*'
                    ? <span className="text-xs font-medium">All projects</span>
                    : <div className="flex flex-wrap gap-1">{u.projects.map((p) => <span key={p} className="mono rounded bg-stone-100 px-1.5">{p}</span>)}</div>}
                </td>
                <td className="px-4 py-2.5">{u.crew ?? <span className="text-stone-400">—</span>}</td>
                <td className="px-4 py-2.5 text-xs text-stone-500">
                  {activeKeys(u.apiKeys)} API key{activeKeys(u.apiKeys) === 1 ? '' : 's'}{u.slackId ? ' · Slack' : ''}
                </td>
                <td className="px-4 py-2.5 text-right"><button className="btn" onClick={() => setEditing(u)}>Edit</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {meta && (
        <section>
          <h2 className="text-lg font-semibold mb-1">What each role can do</h2>
          <p className="text-sm text-stone-500 mb-3">
            Role policy is code, not data (<span className="mono">web/api/src/domain/policy.ts</span>): the app service
            enforces both the web actions and the agent tools, which the AI service only runs once allowed.
          </p>
          <div className="card overflow-hidden">
            <table className="w-full text-sm">
              <thead className="border-b border-line text-xs uppercase tracking-wide text-stone-500">
                <tr>
                  <th className="px-4 py-2 text-left font-medium">Permission</th>
                  {meta.roles.map((r) => <th key={r} className="px-4 py-2 font-medium w-28"><RoleBadge role={r} /></th>)}
                </tr>
              </thead>
              <tbody className="divide-y divide-line/70">
                <GroupRow label="Web" cols={meta.roles.length} />
                {Object.entries(meta.webActions).map(([action, desc]) => (
                  <MatrixRow key={action} name={action} desc={desc} roles={meta.roles} has={(r) => meta.matrix[r].web.includes(action)} />
                ))}
                <GroupRow label="Agent tools (Slack bot, MCP server)" cols={meta.roles.length} />
                {meta.agentTools.map((tool) => (
                  <MatrixRow key={tool} name={tool} roles={meta.roles} has={(r) => meta.matrix[r].agent.includes(tool)} />
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-xs text-stone-500 mt-2">All permissions are further limited to the user's projects; workers only see their own crew's tasks.</p>
        </section>
      )}

      {editing && (
        <UserDialog user={typeof editing === 'string' ? editing : data?.users.find((u) => u.id === editing.id) ?? editing}
          self={me?.userId ?? ''} crews={data?.crews ?? []}
          projectIds={(data?.projects ?? []).map((p) => p.projectId)} roles={meta?.roles ?? ['admin', 'pm', 'worker']}
          onClose={() => setEditing(null)} />
      )}
    </Page>
  );
}

function GroupRow({ label, cols }: { label: string; cols: number }) {
  return <tr className="bg-stone-50"><td colSpan={cols + 1} className="px-4 py-1.5 text-xs font-semibold uppercase tracking-wide text-stone-500">{label}</td></tr>;
}

function MatrixRow({ name, desc, roles, has }: { name: string; desc?: string; roles: Role[]; has: (r: Role) => boolean }) {
  return (
    <tr>
      <td className="px-4 py-2"><span className="mono">{name}</span>{desc && <span className="text-stone-500 text-xs ml-2">{desc}</span>}</td>
      {roles.map((r) => (
        <td key={r} className="px-4 py-2 text-center">
          {has(r) ? <span className="text-ok font-semibold" aria-label="allowed">✓</span> : <span className="text-stone-300" aria-label="denied">—</span>}
        </td>
      ))}
    </tr>
  );
}

function UserDialog({
  user, self, crews, projectIds, roles, onClose,
}: {
  user: UserRow | 'new';
  self: string;
  crews: string[];
  projectIds: string[];
  roles: Role[];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const isNew = user === 'new';
  const [id, setId] = useState(isNew ? '' : user.id);
  const [name, setName] = useState(isNew ? '' : user.name);
  const [role, setRole] = useState<Role>(isNew ? 'pm' : user.role);
  const [all, setAll] = useState(!isNew && user.projects === '*');
  const [selected, setSelected] = useState<string[]>(isNew || user.projects === '*' ? [] : user.projects);
  const [crew, setCrew] = useState(isNew ? '' : user.crew ?? '');
  const [slackId, setSlackId] = useState(isNew ? '' : user.slackId ?? '');
  const [disabled, setDisabled] = useState(!isNew && user.disabled);
  const isSelf = !isNew && user.id === self;

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name,
        role,
        allProjects: role === 'admin' && all,
        projects: role === 'admin' && all ? [] : selected,
        crew: role === 'worker' ? crew : null,
        slackId: slackId.trim() || null,
        disabled,
      };
      return isNew ? api.createUser({ id, ...body }) : api.updateUser(user.id, body);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['users'] });
      onClose();
    },
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    save.mutate();
  }

  const toggle = (p: string) => setSelected((s) => (s.includes(p) ? s.filter((x) => x !== p) : [...s, p].sort()));

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/30 p-4" onClick={onClose}>
      <form onSubmit={submit} onClick={(e) => e.stopPropagation()} className="card w-full max-w-lg p-6 space-y-4 shadow-xl">
        <h2 className="text-lg font-semibold">{isNew ? 'Add user' : `Edit ${user.name}`}</h2>
        <div className="grid grid-cols-2 gap-3">
          <label><span className="label">User id</span>
            <input className="input mono" value={id} onChange={(e) => setId(e.target.value)} disabled={!isNew} required placeholder="jane.doe" />
          </label>
          <label><span className="label">Name</span>
            <input className="input" value={name} onChange={(e) => setName(e.target.value)} required />
          </label>
        </div>

        <div>
          <span className="label">Role</span>
          <div className="flex gap-2">
            {roles.map((r) => (
              <label key={r} className={`flex-1 cursor-pointer rounded border px-3 py-2 text-sm text-center ${role === r ? 'border-hivis bg-hivis/5 font-medium' : 'border-line'} ${isSelf && r !== 'admin' ? 'opacity-40 cursor-not-allowed' : ''}`}>
                <input type="radio" name="role" value={r} checked={role === r} disabled={isSelf && r !== 'admin'}
                  onChange={() => setRole(r)} className="sr-only" />
                {r === 'pm' ? 'Project manager' : r[0].toUpperCase() + r.slice(1)}
              </label>
            ))}
          </div>
        </div>

        <div>
          <span className="label">Projects</span>
          {role === 'admin' && (
            <label className="flex items-center gap-2 text-sm mb-2">
              <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} className="accent-hivis" /> All projects
            </label>
          )}
          {!(role === 'admin' && all) && (
            <div className="grid grid-cols-3 gap-1.5">
              {projectIds.map((p) => (
                <label key={p} className={`flex items-center gap-1.5 rounded border px-2 py-1 text-sm cursor-pointer ${selected.includes(p) ? 'border-ink' : 'border-line'}`}>
                  <input type="checkbox" checked={selected.includes(p)} onChange={() => toggle(p)} className="accent-hivis" />
                  <span className="mono">{p}</span>
                </label>
              ))}
            </div>
          )}
        </div>

        {role === 'worker' && (
          <label className="block"><span className="label">Crew</span>
            <select className="input" value={crew} onChange={(e) => setCrew(e.target.value)} required>
              <option value="">Choose a crew…</option>
              {crews.map((c) => <option key={c}>{c}</option>)}
            </select>
          </label>
        )}

        <label className="block"><span className="label">Slack member id</span>
          <input className="input mono" value={slackId} onChange={(e) => setSlackId(e.target.value)} placeholder="U0123ABCD (optional)" />
        </label>

        {!isNew && <ApiKeys userId={user.id} keys={user.apiKeys} />}

        {!isNew && (
          <label className={`flex items-center gap-2 text-sm ${isSelf ? 'opacity-40' : ''}`}>
            <input type="checkbox" checked={disabled} disabled={isSelf} onChange={(e) => setDisabled(e.target.checked)} className="accent-bad" />
            Disabled (cannot sign in on any surface)
          </label>
        )}

        {save.error && <p className="text-sm text-bad">{(save.error as Error).message}</p>}
        <div className="flex gap-2 pt-2">
          <button className="btn btn-primary" disabled={save.isPending}>{isNew ? 'Create user' : 'Save'}</button>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          {isNew && <span className="ml-auto self-center text-xs text-stone-500">Issue API keys after creating the user.</span>}
        </div>
      </form>
    </div>
  );
}

function activeKeys(keys: ApiKeyRow[]) {
  return keys.filter((k) => !k.revoked).length;
}

function ApiKeys({ userId, keys }: { userId: string; keys: ApiKeyRow[] }) {
  const qc = useQueryClient();
  const [label, setLabel] = useState('');
  const [issued, setIssued] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ['users'] });
  const issue = useMutation({
    mutationFn: () => api.issueApiKey(userId, label.trim() || undefined),
    onSuccess: (r) => {
      setIssued(r.key);
      setLabel('');
      void refresh();
    },
  });
  const revoke = useMutation({ mutationFn: (keyId: number) => api.revokeApiKey(userId, keyId), onSuccess: () => void refresh() });
  const fmt = (d: string | null) => (d ? new Date(d).toLocaleDateString('en-AU') : 'never');
  const live = keys.filter((k) => !k.revoked);

  return (
    <div>
      <span className="label">API keys (web sign-in, MCP clients)</span>
      {live.length > 0 && (
        <ul className="mb-2 divide-y divide-line rounded border border-line text-sm">
          {live.map((k) => (
            <li key={k.id} className="flex items-center gap-2 px-3 py-1.5">
              <span className="font-medium">{k.label ?? `key #${k.id}`}</span>
              <span className="text-xs text-stone-500">created {fmt(k.createdAt)} · last used {fmt(k.lastUsedAt)}</span>
              <button type="button" className="ml-auto text-xs text-bad hover:underline" disabled={revoke.isPending}
                onClick={() => revoke.mutate(k.id)}>Revoke</button>
            </li>
          ))}
        </ul>
      )}
      {issued ? (
        <div className="rounded border border-hivis bg-hivis/5 p-2 text-sm">
          <div className="text-xs text-stone-600 mb-1">Copy this key now — it is stored only as a hash and won't be shown again.</div>
          <code className="mono break-all select-all">{issued}</code>
          <button type="button" className="btn ml-2" onClick={() => navigator.clipboard?.writeText(issued)}>Copy</button>
        </div>
      ) : (
        <div className="flex gap-2">
          <input className="input" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Label, e.g. Claude Desktop" />
          <button type="button" className="btn whitespace-nowrap" disabled={issue.isPending} onClick={() => issue.mutate()}>Issue key</button>
        </div>
      )}
      {(issue.error || revoke.error) && <p className="text-sm text-bad mt-1">{((issue.error || revoke.error) as Error).message}</p>}
    </div>
  );
}
