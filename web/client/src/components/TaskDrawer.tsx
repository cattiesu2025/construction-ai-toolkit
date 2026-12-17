import { useState, type FormEvent } from 'react';
import type { Dependency, Task } from '../lib/api';
import { date } from '../lib/format';

export type TaskDraft = Partial<Task>;

const EMPTY: TaskDraft = {
  taskName: '', taskType: '', plannedStart: '', plannedEnd: '', assignedCrew: '', location: '',
  isCriticalPath: false, notes: '',
};

/**
 * Create / edit a task. Structural fields need task.edit; workers with
 * task.progress on their own crew only get the progress fields.
 */
export function TaskDrawer({
  task, crews, deps, tasks, canCreate, onClose, onSave, onDelete,
}: {
  task: Task | 'new';
  crews: string[];
  deps: Dependency[];
  tasks: Task[];
  canCreate: boolean;
  onClose: () => void;
  onSave: (draft: TaskDraft) => Promise<void>;
  onDelete: (t: Task) => Promise<void>;
}) {
  const isNew = task === 'new';
  const editStructure = isNew ? canCreate : task.canEdit;
  const editProgress = isNew ? false : task.canUpdateProgress;
  const [draft, setDraft] = useState<TaskDraft>(isNew ? EMPTY : task);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof Task>(k: K, v: Task[K] | null) => setDraft((d) => ({ ...d, [k]: v }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSave(isNew ? draft : changedFields(task, draft));
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const name = (id: string) => tasks.find((t) => t.taskId === id)?.taskName ?? id;
  const preds = isNew ? [] : deps.filter((d) => d.successorId === task.taskId).map((d) => d.predecessorId);
  const succs = isNew ? [] : deps.filter((d) => d.predecessorId === task.taskId).map((d) => d.successorId);

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/20" onClick={onClose}>
      <form onSubmit={submit} onClick={(e) => e.stopPropagation()}
        className="h-full w-full max-w-md overflow-y-auto bg-white border-l border-line shadow-xl flex flex-col">
        <div className="px-5 py-4 border-b border-line flex items-start justify-between">
          <div>
            <div className="mono text-stone-500">{isNew ? 'New task' : task.taskId}</div>
            <h2 className="text-lg font-semibold leading-tight">{isNew ? 'Add a task' : task.taskName}</h2>
            {!isNew && !editStructure && (
              <p className="text-xs text-stone-500 mt-1">
                {editProgress ? 'You can update progress on this task.' : 'Read only for your role.'}
              </p>
            )}
          </div>
          <button type="button" onClick={onClose} className="text-stone-400 hover:text-ink text-xl leading-none" aria-label="Close">×</button>
        </div>

        <div className="p-5 space-y-5 flex-1">
          <fieldset disabled={!editStructure} className="space-y-3">
            <legend className="text-sm font-semibold mb-2">Sequence &amp; plan</legend>
            <Field label="Task name"><input className="input" required value={draft.taskName ?? ''} onChange={(e) => set('taskName', e.target.value)} /></Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Type"><input className="input" required list="task-types" value={draft.taskType ?? ''} onChange={(e) => set('taskType', e.target.value)} /></Field>
              <Field label="Crew">
                <input className="input" required list="crews" value={draft.assignedCrew ?? ''} onChange={(e) => set('assignedCrew', e.target.value)} />
              </Field>
              <Field label="Planned start"><input type="date" className="input" required value={draft.plannedStart ?? ''} onChange={(e) => set('plannedStart', e.target.value)} /></Field>
              <Field label="Planned end"><input type="date" className="input" required value={draft.plannedEnd ?? ''} onChange={(e) => set('plannedEnd', e.target.value)} /></Field>
            </div>
            <Field label="Location"><input className="input" required value={draft.location ?? ''} onChange={(e) => set('location', e.target.value)} /></Field>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={Boolean(draft.isCriticalPath)} onChange={(e) => set('isCriticalPath', e.target.checked)} className="accent-hivis" />
              On the critical path
            </label>
            <datalist id="crews">{crews.map((c) => <option key={c} value={c} />)}</datalist>
            <datalist id="task-types">{[...new Set(tasks.map((t) => t.taskType))].map((c) => <option key={c} value={c} />)}</datalist>
          </fieldset>

          {!isNew && (
            <fieldset disabled={!editProgress} className="space-y-3">
              <legend className="text-sm font-semibold mb-2">Progress</legend>
              <Field label={`Actual progress — ${Math.round(draft.actualProgressPct ?? 0)}% (planned ${task.plannedProgressPct}%)`}>
                <input type="range" min={0} max={100} step={1} className="w-full accent-hivis"
                  value={draft.actualProgressPct ?? 0} onChange={(e) => set('actualProgressPct', Number(e.target.value))} />
              </Field>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Actual start"><input type="date" className="input" value={draft.actualStart ?? ''} onChange={(e) => set('actualStart', e.target.value || null)} /></Field>
                <Field label="Actual end"><input type="date" className="input" value={draft.actualEnd ?? ''} onChange={(e) => set('actualEnd', e.target.value || null)} /></Field>
              </div>
              <Field label="Notes"><textarea className="input min-h-20" value={draft.notes ?? ''} onChange={(e) => set('notes', e.target.value || null)} /></Field>
            </fieldset>
          )}

          {!isNew && (preds.length > 0 || succs.length > 0) && (
            <div className="text-sm space-y-2">
              <div className="font-semibold">Dependencies</div>
              {preds.length > 0 && <DepList label="After" ids={preds} name={name} />}
              {succs.length > 0 && <DepList label="Before" ids={succs} name={name} />}
              <p className="text-xs text-stone-500">Edit dependencies on the Workflow tab.</p>
            </div>
          )}

          {!isNew && (
            <p className="text-xs text-stone-500">
              Planned {date(task.plannedStart)} → {date(task.plannedEnd)}
              {task.overdue && <span className="text-bad font-medium"> · overdue</span>}
            </p>
          )}
          {error && <p className="text-sm text-bad">{error}</p>}
        </div>

        <div className="px-5 py-3 border-t border-line flex items-center gap-2">
          {(editStructure || editProgress) && (
            <button className="btn btn-primary" disabled={busy}>{isNew ? 'Create task' : 'Save changes'}</button>
          )}
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          {!isNew && task.canEdit && (
            <button type="button" className="btn btn-danger ml-auto" disabled={busy}
              onClick={async () => {
                if (!confirm(`Delete ${task.taskId} "${task.taskName}" and its dependencies?`)) return;
                setBusy(true);
                try { await onDelete(task); onClose(); } catch (err) { setError((err as Error).message); setBusy(false); }
              }}>
              Delete
            </button>
          )}
        </div>
      </form>
    </div>
  );
}

function changedFields(orig: Task, draft: TaskDraft): TaskDraft {
  const keys: (keyof Task)[] = [
    'taskName', 'taskType', 'plannedStart', 'plannedEnd', 'assignedCrew', 'location', 'isCriticalPath',
    'actualStart', 'actualEnd', 'actualProgressPct', 'notes',
  ];
  const out: Record<string, unknown> = {};
  for (const k of keys) if (draft[k] !== orig[k]) out[k] = draft[k];
  return out as TaskDraft;
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block"><span className="label">{label}</span>{children}</label>;
}

function DepList({ label, ids, name }: { label: string; ids: string[]; name: (id: string) => string }) {
  return (
    <div className="flex gap-2">
      <span className="w-12 text-stone-500">{label}</span>
      <ul className="space-y-0.5">{ids.map((id) => <li key={id}><span className="mono text-stone-500">{id}</span> {name(id)}</li>)}</ul>
    </div>
  );
}
