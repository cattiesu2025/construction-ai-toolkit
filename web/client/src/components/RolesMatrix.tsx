import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { api, type RoleRow, type RolesResponse } from '../lib/api';
import { RoleBadge } from '../pages/LoginPage';

/**
 * The role × permission matrix, editable. Toggle cells, then save; the app
 * service validates every change (crew-unsafe permissions, lock-out guards)
 * and audits it. The built-in admin column is fixed.
 */
export function RolesMatrix({ data, myRole }: { data: RolesResponse; myRole: string }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Record<string, Set<string>>>({});
  const [editing, setEditing] = useState<RoleRow | 'new' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const perms = (r: RoleRow) => draft[r.id] ?? new Set(r.permissions);
  const dirty = data.roles.filter((r) => draft[r.id] && !sameSet(draft[r.id], new Set(r.permissions)));

  const save = useMutation({
    mutationFn: () => Promise.all(dirty.map((r) => api.updateRole(r.id, { permissions: [...perms(r)] }))),
    onSuccess: () => {
      setDraft({});
      setError(null);
      void qc.invalidateQueries({ queryKey: ['roles'] });
      void qc.invalidateQueries({ queryKey: ['me'] });
    },
    onError: (e: Error) => setError(e.message),
  });

  function toggle(r: RoleRow, perm: string) {
    const next = new Set(perms(r));
    if (next.has(perm)) next.delete(perm);
    else next.add(perm);
    setDraft((d) => ({ ...d, [r.id]: next }));
  }

  const cell = (r: RoleRow, perm: string) => {
    if (r.system) {
      return (
        <td key={r.id} className="px-2 py-2 text-center text-ok font-semibold" title="Built-in: always has every permission">✓</td>
      );
    }
    const has = perms(r).has(perm);
    const unsafe = r.crewScoped ? data.crewUnsafe[perm] : undefined;
    const locked = r.system || (unsafe && !has);
    const title = r.system
      ? 'Built-in: always has every permission'
      : unsafe ? `Not for crew-scoped roles: ${unsafe}` : undefined;
    return (
      <td key={r.id} className={`px-2 py-2 text-center ${draft[r.id]?.has(perm) !== new Set(r.permissions).has(perm) && draft[r.id] ? 'bg-hivis/5' : ''}`}>
        <input type="checkbox" checked={has} disabled={Boolean(locked)} title={title} aria-label={`${r.name}: ${perm}`}
          onChange={() => toggle(r, perm)}
          className={`h-4 w-4 accent-ok ${locked ? 'opacity-30 cursor-not-allowed' : 'cursor-pointer'}`} />
      </td>
    );
  };

  const group = (label: string) => (
    <tr className="bg-stone-50">
      <td colSpan={data.roles.length + 1} className="px-4 py-1.5 text-xs font-semibold uppercase tracking-wide text-stone-500">{label}</td>
    </tr>
  );

  return (
    <section>
      <div className="flex items-end justify-between mb-3 gap-4">
        <div>
          <h2 className="text-lg font-semibold mb-1">Roles and what they can do</h2>
          <p className="text-sm text-stone-500 max-w-3xl">
            Tick a box to grant a permission, then save. Changes apply on the next request, on every surface. Greyed-out
            boxes on crew-scoped roles show permissions whose data covers every crew — hover for why.
          </p>
        </div>
        <button className="btn whitespace-nowrap" onClick={() => setEditing('new')}>+ Add role</button>
      </div>

      <div className="card overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="border-b border-line text-xs text-stone-500">
            <tr>
              <th className="px-4 py-2 text-left font-medium uppercase tracking-wide">Permission</th>
              {data.roles.map((r) => (
                <th key={r.id} className="px-2 py-2 font-medium w-32 align-bottom">
                  <button className="group flex flex-col items-center gap-1 mx-auto" onClick={() => setEditing(r)}
                    title={r.system ? 'Built-in role' : 'Edit role'}>
                    <RoleBadge role={r.id} />
                    <span className="normal-case text-[11px] text-stone-500 group-hover:text-ink">
                      {r.name} · {r.userCount} user{r.userCount === 1 ? '' : 's'}
                    </span>
                    {r.crewScoped && <span className="normal-case text-[10px] text-stone-400">own crew only</span>}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line/70">
            {group('Web')}
            {Object.entries(data.webActions).map(([action, desc]) => (
              <tr key={action}>
                <td className="px-4 py-2"><span className="mono">{action}</span><span className="text-stone-500 text-xs ml-2">{desc}</span></td>
                {data.roles.map((r) => cell(r, action))}
              </tr>
            ))}
            {group('Agent tools (Slack bot, MCP server)')}
            {data.agentTools.map((tool) => (
              <tr key={tool}>
                <td className="px-4 py-2 mono">{tool}</td>
                {data.roles.map((r) => cell(r, tool))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-3 flex items-center gap-3 min-h-9">
        {dirty.length > 0 && (
          <>
            <button className="btn btn-primary" disabled={save.isPending} onClick={() => save.mutate()}>
              Save changes to {dirty.map((r) => r.name).join(', ')}
            </button>
            <button className="btn" onClick={() => { setDraft({}); setError(null); }}>Discard</button>
          </>
        )}
        {error && <span className="text-sm text-bad">{error}</span>}
        <span className="ml-auto text-xs text-stone-500">All permissions are further limited to each user's projects.</span>
      </div>

      {editing && (
        <RoleDialog role={editing} roles={data.roles} crewUnsafe={data.crewUnsafe} myRole={myRole} onClose={() => setEditing(null)} />
      )}
    </section>
  );
}

function RoleDialog({ role, roles, crewUnsafe, myRole, onClose }: {
  role: RoleRow | 'new';
  roles: RoleRow[];
  crewUnsafe: Record<string, string>;
  myRole: string;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const isNew = role === 'new';
  const readOnly = !isNew && role.system;
  const [id, setId] = useState(isNew ? '' : role.id);
  const [name, setName] = useState(isNew ? '' : role.name);
  const [description, setDescription] = useState(isNew ? '' : role.description);
  const [crewScoped, setCrewScoped] = useState(!isNew && role.crewScoped);
  const [allProjects, setAllProjects] = useState(!isNew && role.allProjectsAllowed);
  const [copyFrom, setCopyFrom] = useState('');
  const done = () => {
    void qc.invalidateQueries({ queryKey: ['roles'] });
    void qc.invalidateQueries({ queryKey: ['users'] });
    onClose();
  };

  const save = useMutation({
    mutationFn: () => {
      const body = { name, description, crewScoped, allProjectsAllowed: allProjects };
      // A crew-scoped role drops the permissions whose data covers every crew.
      const fit = (perms: string[]) => (crewScoped ? perms.filter((x) => !crewUnsafe[x]) : perms);
      if (!isNew) return api.updateRole(role.id, { ...body, permissions: fit(role.permissions) });
      const source = roles.find((r) => r.id === copyFrom);
      return api.createRole({ id, ...body, permissions: fit(source ? source.permissions : ['project.view']) });
    },
    onSuccess: done,
  });
  const remove = useMutation({ mutationFn: () => api.deleteRole((role as RoleRow).id), onSuccess: done });

  function submit(e: FormEvent) {
    e.preventDefault();
    save.mutate();
  }

  const err = (save.error || remove.error) as Error | null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/30 p-4" onClick={onClose}>
      <form onSubmit={submit} onClick={(e) => e.stopPropagation()} className="card w-full max-w-lg p-6 space-y-4 shadow-xl">
        <h2 className="text-lg font-semibold">{isNew ? 'Add role' : readOnly ? `${role.name} (built in)` : `Edit ${role.name}`}</h2>
        {readOnly && (
          <p className="text-sm text-stone-600">
            The admin role always holds every permission, so there is always someone who can manage users and roles.
          </p>
        )}
        <div className="grid grid-cols-2 gap-3">
          <label><span className="label">Role id</span>
            <input className="input mono" value={id} onChange={(e) => setId(e.target.value.toLowerCase())} disabled={!isNew}
              required placeholder="safety_officer" pattern="[a-z][a-z0-9_]{1,31}" title="2-32 lowercase letters, digits or _" />
          </label>
          <label><span className="label">Name</span>
            <input className="input" value={name} onChange={(e) => setName(e.target.value)} required disabled={readOnly} placeholder="Safety officer" />
          </label>
        </div>
        <label className="block"><span className="label">Description</span>
          <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} disabled={readOnly} />
        </label>

        <fieldset disabled={readOnly} className="space-y-2">
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="accent-hivis mt-0.5" checked={crewScoped}
              onChange={(e) => { setCrewScoped(e.target.checked); if (e.target.checked) setAllProjects(false); }} />
            <span><b>Crew-scoped</b> — users need a crew and see and update only their crew's tasks. Permissions whose
              data covers every crew (defects, compliance, forecasts, editing the plan, admin pages) are removed.</span>
          </label>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="accent-hivis mt-0.5" checked={allProjects} disabled={crewScoped}
              onChange={(e) => setAllProjects(e.target.checked)} />
            <span><b>May be given all projects</b> — otherwise each user is limited to the projects assigned to them.</span>
          </label>
        </fieldset>

        {isNew && (
          <label className="block"><span className="label">Start with the permissions of</span>
            <select className="input" value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)}>
              <option value="">Nothing (view projects only)</option>
              {roles.filter((r) => !r.system).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
            <span className="text-xs text-stone-500">Then fine-tune in the matrix.</span>
          </label>
        )}

        {err && <p className="text-sm text-bad">{err.message}</p>}
        <div className="flex gap-2 pt-2">
          {!readOnly && <button className="btn btn-primary" disabled={save.isPending}>{isNew ? 'Create role' : 'Save'}</button>}
          <button type="button" className="btn" onClick={onClose}>{readOnly ? 'Close' : 'Cancel'}</button>
          {!isNew && !readOnly && (
            <button type="button" className="btn btn-danger ml-auto" disabled={remove.isPending || role.userCount > 0 || role.id === myRole}
              title={role.userCount > 0 ? 'Move its users to another role first' : undefined}
              onClick={() => remove.mutate()}>
              Delete role
            </button>
          )}
        </div>
      </form>
    </div>
  );
}

function sameSet(a: Set<string>, b: Set<string>) {
  return a.size === b.size && [...a].every((x) => b.has(x));
}
