import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { Gantt } from '../components/Gantt';
import { InsightsPanel } from '../components/InsightsPanel';
import { StatusBadge } from '../components/StatusBadge';
import { TaskDrawer, type TaskDraft } from '../components/TaskDrawer';
import { WorkflowGraph } from '../components/WorkflowGraph';
import { api, type Dependency, type ProjectDetail, type Task } from '../lib/api';
import { date, money, pct, signedPct } from '../lib/format';
import { Page } from './DashboardPage';

const TABS = [
  { id: 'timeline', label: 'Timeline' },
  { id: 'workflow', label: 'Workflow' },
  { id: 'tasks', label: 'Tasks' },
  { id: 'risk', label: 'Defects & compliance' },
  { id: 'insights', label: 'AI forecast' },
] as const;
type TabId = (typeof TABS)[number]['id'];

export default function ProjectPage() {
  const { id = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const tab = (params.get('tab') as TabId) ?? 'timeline';
  const qc = useQueryClient();
  const { data: p, isLoading, error } = useQuery({ queryKey: ['project', id], queryFn: () => api.project(id) });
  const [open, setOpen] = useState<Task | 'new' | null>(null);
  const [toast, setToast] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['project', id] });
    void qc.invalidateQueries({ queryKey: ['projects'] });
  };
  const flash = (kind: 'ok' | 'err', text: string) => {
    setToast({ kind, text });
    setTimeout(() => setToast(null), 3500);
  };

  const addDep = useMutation({
    mutationFn: (d: Dependency) => api.addDependency(id, d),
    onSuccess: (d) => { flash('ok', `Added ${d.predecessorId} → ${d.successorId}`); refresh(); },
    onError: (e: Error) => flash('err', e.message),
  });
  const removeDep = useMutation({
    mutationFn: (d: Dependency) => api.removeDependency(id, d),
    onSuccess: () => { flash('ok', 'Dependency removed'); refresh(); },
    onError: (e: Error) => flash('err', e.message),
  });

  if (isLoading) return <Page><p className="text-stone-500">Loading…</p></Page>;
  if (error || !p) return <Page><p className="text-bad">{(error as Error)?.message ?? 'Not found'}</p><Link to="/" className="underline text-sm">Back</Link></Page>;

  const crews = [...new Set(p.tasks.map((t) => t.assignedCrew))].sort();

  async function save(draft: TaskDraft) {
    if (open === 'new') {
      const t = await api.createTask(id, draft);
      flash('ok', `Created ${t.taskId}`);
    } else if (open) {
      if (!Object.keys(draft).length) return;
      await api.updateTask(open.taskId, draft);
      flash('ok', `Saved ${open.taskId}`);
    }
    refresh();
  }

  async function remove(t: Task) {
    await api.deleteTask(t.taskId);
    flash('ok', `Deleted ${t.taskId}`);
    refresh();
  }

  return (
    <Page>
      <Link to="/" className="text-sm text-stone-500 hover:text-ink">← Portfolio</Link>
      <Header p={p} />

      <div className="flex items-end justify-between border-b border-line mt-6">
        <nav className="flex gap-1">
          {TABS.filter((t) => (t.id !== 'risk' || p.defects) && (t.id !== 'insights' || p.canSeeInsights)).map((t) => (
            <button key={t.id} onClick={() => setParams({ tab: t.id })}
              className={`px-3 py-2 text-sm -mb-px border-b-2 ${tab === t.id ? 'border-hivis font-medium' : 'border-transparent text-stone-500 hover:text-ink'}`}>
              {t.label}
            </button>
          ))}
        </nav>
        {p.canEdit && <button className="btn btn-primary mb-2" onClick={() => setOpen('new')}>+ Add task</button>}
      </div>

      <div className="card mt-4 overflow-hidden">
        {tab === 'timeline' && <Gantt tasks={p.tasks} asOfDate={p.asOfDate} onSelect={setOpen} />}
        {tab === 'workflow' && (
          <WorkflowGraph tasks={p.tasks} deps={p.dependencies} editable={p.canEdit}
            onSelect={setOpen} onConnect={(d) => addDep.mutate(d)} onRemove={(d) => removeDep.mutate(d)} />
        )}
        {tab === 'tasks' && <TaskTable tasks={p.tasks} onSelect={setOpen} />}
        {tab === 'risk' && <RiskTab p={p} />}
        {tab === 'insights' && p.canSeeInsights && <InsightsPanel projectId={p.projectId} />}
      </div>

      {open && (
        <TaskDrawer key={open === 'new' ? 'new' : open.taskId} task={open} crews={crews} deps={p.dependencies}
          tasks={p.tasks} canCreate={p.canEdit} onClose={() => setOpen(null)} onSave={save} onDelete={remove} />
      )}
      {toast && (
        <div className={`fixed bottom-5 right-5 z-50 rounded px-4 py-2 text-sm text-white shadow-lg ${toast.kind === 'ok' ? 'bg-ink' : 'bg-bad'}`}>
          {toast.text}
        </div>
      )}
    </Page>
  );
}

function Header({ p }: { p: ProjectDetail }) {
  const { plannedPct, actualPct, variancePct, status } = p.progress;
  return (
    <header className="mt-2 flex flex-wrap items-end justify-between gap-6">
      <div>
        <div className="flex items-center gap-2">
          <span className="mono text-stone-500">{p.projectId}</span>
          <StatusBadge status={status} />
          {p.scopedToCrew && <span className="text-xs text-stone-500">· showing {p.scopedToCrew} only</span>}
        </div>
        <h1 className="text-2xl font-semibold tracking-tight">{p.projectName}</h1>
        <p className="text-sm text-stone-500">
          {p.client} · {p.location}, {p.city} · PM {p.projectManager} · {money(p.budgetAud)} · {date(p.startDate)} → {date(p.plannedEndDate)}
        </p>
      </div>
      <dl className="flex gap-6 text-sm">
        <div><dt className="text-stone-500 text-xs">Actual</dt><dd className="text-xl font-semibold tabular-nums">{pct(actualPct)}</dd></div>
        <div><dt className="text-stone-500 text-xs">Planned</dt><dd className="text-xl font-semibold tabular-nums text-stone-500">{pct(plannedPct)}</dd></div>
        <div><dt className="text-stone-500 text-xs">Variance</dt><dd className={`text-xl font-semibold tabular-nums ${variancePct < -5 ? 'text-bad' : 'text-ok'}`}>{signedPct(variancePct)}</dd></div>
      </dl>
    </header>
  );
}

function TaskTable({ tasks, onSelect }: { tasks: Task[]; onSelect: (t: Task) => void }) {
  return (
    <table className="w-full text-sm">
      <thead className="text-left text-xs uppercase tracking-wide text-stone-500 border-b border-line">
        <tr>
          {['ID', 'Task', 'Crew', 'Planned', 'Actual', 'Progress', ''].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}
        </tr>
      </thead>
      <tbody className="divide-y divide-line/70">
        {tasks.map((t) => (
          <tr key={t.taskId} onClick={() => onSelect(t)} className="hover:bg-stone-50 cursor-pointer">
            <td className={`px-3 py-2 mono ${t.isCriticalPath ? 'text-hivis font-medium' : 'text-stone-500'}`}>{t.taskId}</td>
            <td className="px-3 py-2">
              <div className="font-medium">{t.taskName}</div>
              <div className="text-xs text-stone-500">{t.taskType}</div>
            </td>
            <td className="px-3 py-2">{t.assignedCrew}</td>
            <td className="px-3 py-2 whitespace-nowrap text-xs">{date(t.plannedStart)} → {date(t.plannedEnd)}</td>
            <td className="px-3 py-2 whitespace-nowrap text-xs">{t.actualStart ? `${date(t.actualStart)} → ${t.actualEnd ? date(t.actualEnd) : '…'}` : '—'}</td>
            <td className="px-3 py-2 w-40">
              <div className="flex items-center gap-2">
                <div className="relative h-1.5 flex-1 rounded-full bg-stone-100 overflow-hidden">
                  <div className={`absolute inset-y-0 left-0 ${t.overdue ? 'bg-bad' : 'bg-ink'}`} style={{ width: `${t.actualProgressPct}%` }} />
                  <div className="absolute inset-y-0 w-px bg-hivis" style={{ left: `${t.plannedProgressPct}%` }} />
                </div>
                <span className="tabular-nums text-xs w-9 text-right">{Math.round(t.actualProgressPct)}%</span>
              </div>
            </td>
            <td className="px-3 py-2 text-xs">{t.overdue && <span className="text-bad font-medium">Overdue</span>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const SEV = { critical: 'bg-bad text-white', high: 'bg-red-100 text-bad', medium: 'bg-amber-100 text-warn', low: 'bg-stone-100 text-stone-600' } as Record<string, string>;
const COMP = { compliant: 'text-ok', non_compliant: 'text-bad font-medium', in_review: 'text-warn' } as Record<string, string>;

function RiskTab({ p }: { p: ProjectDetail }) {
  return (
    <div className="grid lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-line">
      <section className="p-4">
        <h3 className="text-sm font-semibold mb-3">Defects</h3>
        <ul className="space-y-2">
          {(p.defects ?? []).map((d) => (
            <li key={d.defectId} className={`text-sm ${d.status === 'resolved' ? 'opacity-50' : ''}`}>
              <div className="flex items-center gap-2">
                <span className={`rounded px-1.5 text-[11px] font-semibold uppercase ${SEV[d.severity] ?? ''}`}>{d.severity}</span>
                <span className="mono text-stone-500">{d.defectId}</span>
                {d.taskId && <span className="mono text-stone-400">on {d.taskId}</span>}
                <span className="ml-auto text-xs text-stone-500">{d.status} · {money(d.costToFixAud)}</span>
              </div>
              <p className="text-stone-700 mt-0.5">{d.description}</p>
            </li>
          ))}
          {!p.defects?.length && <li className="text-sm text-stone-500">No defects recorded.</li>}
        </ul>
      </section>
      <section className="p-4">
        <h3 className="text-sm font-semibold mb-3">Compliance</h3>
        <table className="w-full text-sm">
          <tbody className="divide-y divide-line/70">
            {(p.compliance ?? []).map((c) => (
              <tr key={c.complianceId}>
                <td className="py-1.5 pr-2 mono text-stone-500 whitespace-nowrap">{c.regulationCode}</td>
                <td className="py-1.5 pr-2">{c.regulationName}<div className="text-xs text-stone-500">{c.responsibleParty} · due {date(c.dueDate)}</div></td>
                <td className={`py-1.5 text-right whitespace-nowrap ${COMP[c.status] ?? ''}`}>{c.status.replace('_', ' ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
