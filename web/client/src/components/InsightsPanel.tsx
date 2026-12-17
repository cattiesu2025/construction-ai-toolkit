import { useQuery } from '@tanstack/react-query';
import { api, type Insights } from '../lib/api';
import { date } from '../lib/format';

const SEVERITY: Record<string, string> = {
  LOW: 'bg-emerald-50 text-ok border-ok/30',
  MEDIUM: 'bg-amber-50 text-warn border-warn/40',
  HIGH: 'bg-red-50 text-bad border-bad/30',
  CRITICAL: 'bg-bad text-white border-bad',
};

/** AI risk assessment and Monte Carlo finish forecast, computed by the AI service on request. */
export function InsightsPanel({ projectId }: { projectId: string }) {
  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['insights', projectId],
    queryFn: () => api.insights(projectId),
    staleTime: 60_000,
    retry: false,
  });

  if (isLoading) return <p className="p-6 text-sm text-stone-500">Running the risk assessment and forecast…</p>;
  if (error || !data) {
    return (
      <div className="p-6 text-sm">
        <p className="text-bad">{(error as Error)?.message ?? 'No insights'}</p>
        <button className="btn mt-2" onClick={() => refetch()}>Retry</button>
      </div>
    );
  }
  return (
    <div className="p-5 space-y-6">
      <div className="flex items-start justify-between gap-4">
        <p className="text-xs text-stone-500 max-w-2xl">
          From the AI service: rule-based risk findings, then a Monte Carlo simulation of the remaining schedule using
          historical duration ratios for each task type and local rain days.
        </p>
        <button className="btn whitespace-nowrap" onClick={() => refetch()} disabled={isFetching}>{isFetching ? 'Running…' : 'Re-run'}</button>
      </div>
      <Forecast f={data.forecast} />
      <Findings a={data.assessment} />
    </div>
  );
}

function Forecast({ f }: { f: Insights['forecast'] }) {
  if (!f) return <p className="text-sm text-stone-500">No remaining work to forecast.</p>;
  const late = f.prob_late_beyond_tolerance;
  const tiles = [
    { label: 'Planned finish (task plan)', value: date(f.planned_finish) },
    { label: 'Likely finish (P50)', value: date(f.project_finish.p50) },
    { label: 'Safe to commit (P80)', value: date(f.project_finish.p80) },
    { label: 'Worst case (P90)', value: date(f.project_finish.p90) },
  ];
  return (
    <section>
      <h3 className="text-sm font-semibold mb-2">Finish forecast</h3>
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        {tiles.map((t) => (
          <div key={t.label} className="rounded border border-line p-3">
            <div className="text-xs text-stone-500">{t.label}</div>
            <div className="text-lg font-semibold tabular-nums">{t.value}</div>
          </div>
        ))}
        <div className={`rounded border p-3 ${late >= 0.5 ? 'border-bad/40 bg-red-50' : late >= 0.2 ? 'border-warn/40 bg-amber-50' : 'border-line'}`}>
          <div className="text-xs text-stone-500">Late by over {f.late_tolerance_days} days</div>
          <div className="text-lg font-semibold tabular-nums">{Math.round(late * 100)}%</div>
          <div className="text-xs text-stone-500">on time: {Math.round(f.prob_finish_by_planned * 100)}%</div>
        </div>
      </div>

      {f.drivers.length > 0 && (
        <div className="mt-4">
          <h4 className="text-xs font-medium uppercase tracking-wide text-stone-500 mb-1">What drives the finish date</h4>
          <ul className="space-y-1.5">
            {f.drivers.map((d) => (
              <li key={d.task_id} className="grid grid-cols-[4rem_1fr_10rem_6rem] items-center gap-3 text-sm">
                <span className="mono text-stone-500">{d.task_id}</span>
                <span className="truncate">{d.task_name}</span>
                <span className="h-2 rounded bg-stone-100 overflow-hidden" title={`On the critical path in ${Math.round(d.criticality_index * 100)}% of runs`}>
                  <span className="block h-full bg-hivis" style={{ width: `${d.criticality_index * 100}%` }} />
                </span>
                <span className="text-xs text-stone-500 tabular-nums">{Math.round(d.criticality_index * 100)}% critical</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-xs text-stone-400 mt-3">{f.runs.toLocaleString('en-AU')} runs · {f.method}</p>
    </section>
  );
}

function Findings({ a }: { a: Insights['assessment'] }) {
  return (
    <section>
      <div className="flex items-center gap-2 mb-2">
        <h3 className="text-sm font-semibold">Risk assessment</h3>
        <span className={`rounded border px-2 py-0.5 text-xs font-semibold ${SEVERITY[a.severity] ?? ''}`}>{a.severity}</span>
        {a.project_slip_days != null && a.project_slip_days > 0 && (
          <span className="text-xs text-stone-500">critical path forecast {a.project_slip_days} days past plan</span>
        )}
      </div>
      {a.findings.length === 0 ? (
        <p className="text-sm text-stone-500">No risks found.</p>
      ) : (
        <ul className="divide-y divide-line rounded border border-line">
          {a.findings.map((f, i) => (
            <li key={i} className="flex gap-3 px-3 py-2 text-sm">
              <span className={`shrink-0 self-start rounded border px-1.5 text-[11px] font-semibold ${SEVERITY[f.severity] ?? ''}`}>{f.severity}</span>
              <span className="flex-1">{f.summary}</span>
              <span className="mono text-xs text-stone-400 whitespace-nowrap">{f.source}{f.task_id ? ` · ${f.task_id}` : ''}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
