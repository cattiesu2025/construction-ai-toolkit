import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { StatusBadge } from '../components/StatusBadge';
import { api, type ProjectSummary } from '../lib/api';
import { useAuth } from '../lib/auth';
import { date, money, pct, signedPct } from '../lib/format';

export default function DashboardPage() {
  const { me } = useAuth();
  const { data: projects, isLoading, error } = useQuery({ queryKey: ['projects'], queryFn: api.projects });

  if (isLoading) return <Page><p className="text-stone-500">Loading projects…</p></Page>;
  if (error) return <Page><p className="text-bad">{(error as Error).message}</p></Page>;
  const list = projects ?? [];

  const behind = list.filter((p) => p.progress.status === 'behind').length;
  const criticalOverdue = list.reduce((s, p) => s + p.criticalOverdue, 0);
  const openCritical = list.reduce((s, p) => s + (p.openDefects?.critical ?? 0), 0);
  const nonCompliant = list.reduce((s, p) => s + (p.compliance?.non_compliant ?? 0), 0);
  const isWorker = Boolean(me?.crewScoped);

  const chartData = list.map((p) => ({
    name: p.projectId,
    Planned: p.progress.plannedPct,
    Actual: p.progress.actualPct,
  }));

  return (
    <Page>
      <header className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight">Portfolio</h1>
        <p className="text-sm text-stone-500">
          {isWorker
            ? `Showing ${me?.crew}'s tasks on your assigned projects.`
            : 'Planned vs actual progress, weighted by task duration.'}
        </p>
      </header>

      <section className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
        <Kpi label="Projects behind" value={`${behind} / ${list.length}`} tone={behind ? 'bad' : 'ok'} />
        <Kpi label="Critical-path tasks overdue" value={criticalOverdue} tone={criticalOverdue ? 'bad' : 'ok'} />
        {!isWorker && <Kpi label="Open critical defects" value={openCritical} tone={openCritical ? 'bad' : 'ok'} />}
        {!isWorker && <Kpi label="Non-compliant items" value={nonCompliant} tone={nonCompliant ? 'warn' : 'ok'} />}
      </section>

      <section className="card p-4 mb-6">
        <h2 className="text-sm font-semibold mb-3">Progress by project</h2>
        <div className="h-64">
          <ResponsiveContainer>
            <BarChart data={chartData} barGap={2} margin={{ left: -10 }}>
              <CartesianGrid vertical={false} stroke="#e7e3db" />
              <XAxis dataKey="name" tick={{ fontSize: 12, fontFamily: 'IBM Plex Mono' }} tickLine={false} axisLine={false} />
              <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 12 }} tickLine={false} axisLine={false} />
              <Tooltip formatter={(v) => `${v}%`} cursor={{ fill: '#f5f3ef' }} />
              <Legend iconType="square" wrapperStyle={{ fontSize: 12 }} />
              {/* where the plan says each project should be today (the as-of date), not its planned total */}
              <Bar dataKey="Planned" name="Planned by today" fill="#cfc9bd" radius={[2, 2, 0, 0]} />
              <Bar dataKey="Actual" fill="#1c1f23" radius={[2, 2, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>

      <section className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {list.map((p) => <ProjectCard key={p.projectId} p={p} />)}
      </section>
    </Page>
  );
}

function ProjectCard({ p }: { p: ProjectSummary }) {
  const { plannedPct, actualPct, variancePct, status } = p.progress;
  return (
    <Link to={`/projects/${p.projectId}`} className="card p-4 hover:border-stone-400 transition-colors block">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="mono text-stone-500">{p.projectId}</div>
          <div className="font-semibold leading-snug">{p.projectName}</div>
          <div className="text-xs text-stone-500">{p.client} · {p.location}, {p.city}</div>
        </div>
        <StatusBadge status={status} />
      </div>

      <div className="mt-4">
        <div className="flex justify-between text-xs text-stone-500 mb-1">
          <span>Actual {pct(actualPct)} · planned {pct(plannedPct)}</span>
          <span className={variancePct < -5 ? 'text-bad font-medium' : ''}>{signedPct(variancePct)}</span>
        </div>
        <div className="relative h-2.5 rounded-sm bg-stone-100 overflow-hidden">
          <div className="absolute inset-y-0 left-0 bg-ink" style={{ width: `${actualPct}%` }} />
          <div className="absolute inset-y-0 w-0.5 bg-hivis" style={{ left: `calc(${plannedPct}% - 1px)` }} title="Planned" />
        </div>
      </div>

      <dl className="mt-4 grid grid-cols-3 gap-2 text-xs">
        <Stat label="Tasks" value={`${p.completedTasks}/${p.taskCount}`} />
        <Stat label="Overdue" value={p.overdueTasks} warn={p.overdueTasks > 0} />
        <Stat label="Budget" value={money(p.budgetAud)} />
        {p.openDefects && <Stat label="Open defects" value={Object.values(p.openDefects).reduce((a, b) => a + b, 0)} />}
        {p.compliance && <Stat label="Non-compliant" value={p.compliance.non_compliant ?? 0} warn={(p.compliance.non_compliant ?? 0) > 0} />}
        <Stat label="Due" value={date(p.plannedEndDate)} />
      </dl>
    </Link>
  );
}

function Stat({ label, value, warn }: { label: string; value: string | number; warn?: boolean }) {
  return (
    <div>
      <dt className="text-stone-500">{label}</dt>
      <dd className={`font-medium ${warn ? 'text-bad' : ''}`}>{value}</dd>
    </div>
  );
}

function Kpi({ label, value, tone }: { label: string; value: string | number; tone: 'ok' | 'warn' | 'bad' }) {
  const bar = tone === 'bad' ? 'bg-bad' : tone === 'warn' ? 'bg-warn' : 'bg-ok';
  return (
    <div className="card p-4 relative overflow-hidden">
      <span className={`absolute left-0 inset-y-0 w-1 ${bar}`} />
      <div className="text-xs text-stone-500">{label}</div>
      <div className="text-2xl font-semibold mt-1 tabular-nums">{value}</div>
    </div>
  );
}

export function Page({ children }: { children: React.ReactNode }) {
  return <div className="p-6 lg:p-8 max-w-[1400px]">{children}</div>;
}
