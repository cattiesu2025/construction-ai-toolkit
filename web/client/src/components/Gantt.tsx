import type { Task } from '../lib/api';
import { date } from '../lib/format';

const DAY = 86_400_000;
const ROW = 34;
const LABEL_W = 260;

const t = (iso: string) => new Date(`${iso}T00:00:00Z`).getTime();

/**
 * Planned bar (outline) with the actual progress filled in, the actual
 * start→finish window as a thin line underneath, and the as-of date.
 */
export function Gantt({ tasks, asOfDate, onSelect }: { tasks: Task[]; asOfDate: string; onSelect: (t: Task) => void }) {
  if (!tasks.length) return <p className="p-6 text-sm text-stone-500">No tasks.</p>;
  const today = t(asOfDate);
  const starts = tasks.flatMap((x) => [x.plannedStart, x.actualStart].filter(Boolean) as string[]).map(t);
  const ends = tasks.flatMap((x) => [x.plannedEnd, x.actualEnd].filter(Boolean) as string[]).map(t);
  const min = monthStart(Math.min(...starts, today));
  const max = monthEnd(Math.max(...ends, today));
  const span = max - min;
  const x = (ms: number) => ((ms - min) / span) * 100;

  const months: number[] = [];
  for (let m = min; m < max; m = nextMonth(m)) months.push(m);
  const monthFmt = new Intl.DateTimeFormat('en-AU', { month: 'short', timeZone: 'UTC' });

  return (
    <div className="overflow-x-auto">
      <div style={{ minWidth: LABEL_W + Math.max(600, months.length * 56) }}>
        {/* axis */}
        <div className="flex border-b border-line text-[11px] text-stone-500 sticky top-0 bg-white z-10">
          <div style={{ width: LABEL_W }} className="shrink-0 px-3 py-2 font-medium uppercase tracking-wide">Task</div>
          <div className="relative flex-1 h-8">
            {months.map((m) => (
              <div key={m} className="absolute top-0 h-full border-l border-line pl-1 pt-2" style={{ left: `${x(m)}%` }}>
                {monthFmt.format(m)}{new Date(m).getUTCMonth() === 0 ? ` ${new Date(m).getUTCFullYear()}` : ''}
              </div>
            ))}
          </div>
        </div>

        <div className="relative">
          {/* rows */}
          {tasks.map((task) => {
            const ps = t(task.plannedStart);
            const pe = t(task.plannedEnd) + DAY;
            const as = task.actualStart ? t(task.actualStart) : null;
            const ae = task.actualEnd ? t(task.actualEnd) + DAY : as ? today : null;
            return (
              <button key={task.taskId} onClick={() => onSelect(task)}
                className="flex w-full text-left border-b border-line/60 hover:bg-stone-50 group" style={{ height: ROW }}>
                <div style={{ width: LABEL_W }} className="shrink-0 px-3 flex items-center gap-2 text-sm min-w-0">
                  <span className={`mono shrink-0 ${task.isCriticalPath ? 'text-hivis font-medium' : 'text-stone-400'}`}>{task.taskId}</span>
                  <span className="truncate">{task.taskName}</span>
                  {task.overdue && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-bad" title="Overdue" />}
                </div>
                <div className="relative flex-1">
                  <div className="absolute top-[7px] h-3.5 rounded-sm border overflow-hidden"
                    title={`Planned ${date(task.plannedStart)} → ${date(task.plannedEnd)} · ${task.actualProgressPct}% done`}
                    style={{
                      left: `${x(ps)}%`, width: `${Math.max(0.4, x(pe) - x(ps))}%`,
                      borderColor: task.isCriticalPath ? '#f2700e' : '#a8a29e',
                      background: task.isCriticalPath ? '#fdebdc' : '#f1efea',
                    }}>
                    <div className="h-full" style={{ width: `${task.actualProgressPct}%`, background: task.isCriticalPath ? '#f2700e' : '#57534e' }} />
                  </div>
                  {as !== null && ae !== null && (
                    <div className="absolute top-[25px] h-[3px] rounded-full bg-ink/70"
                      title={`Actual ${date(task.actualStart)} → ${task.actualEnd ? date(task.actualEnd) : 'in progress'}`}
                      style={{ left: `${x(as)}%`, width: `${Math.max(0.3, x(ae) - x(as))}%` }} />
                  )}
                </div>
              </button>
            );
          })}
          {/* as-of line */}
          <div className="absolute inset-y-0 pointer-events-none" style={{ left: `calc(${LABEL_W}px + (100% - ${LABEL_W}px) * ${x(today) / 100})` }}>
            <div className="h-full border-l-2 border-dashed border-hivis" />
          </div>
        </div>

        <div className="flex flex-wrap gap-4 px-3 py-3 text-xs text-stone-500">
          <Legend swatch={<span className="inline-block h-3 w-6 rounded-sm border border-stone-400 bg-[#f1efea]"><span className="block h-full w-1/2 bg-stone-600" /></span>}>Planned window, filled by % complete</Legend>
          <Legend swatch={<span className="inline-block h-3 w-6 rounded-sm border border-hivis bg-[#fdebdc]" />}>Critical path</Legend>
          <Legend swatch={<span className="inline-block h-[3px] w-6 rounded-full bg-ink/70" />}>Actual start → finish</Legend>
          <Legend swatch={<span className="inline-block h-3 border-l-2 border-dashed border-hivis" />}>As of {date(asOfDate)}</Legend>
        </div>
      </div>
    </div>
  );
}

function Legend({ swatch, children }: { swatch: React.ReactNode; children: React.ReactNode }) {
  return <span className="inline-flex items-center gap-1.5">{swatch}{children}</span>;
}

function monthStart(ms: number) {
  const d = new Date(ms);
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1);
}
function nextMonth(ms: number) {
  const d = new Date(ms);
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1);
}
function monthEnd(ms: number) {
  return nextMonth(ms);
}
