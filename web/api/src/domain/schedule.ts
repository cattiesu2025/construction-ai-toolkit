/** Pure schedule maths: dates, progress roll-ups and dependency-graph checks. */

const DAY_MS = 86_400_000;

export function toIsoDate(d: Date): string;
export function toIsoDate(d: Date | null): string | null;
export function toIsoDate(d: Date | null): string | null {
  return d ? d.toISOString().slice(0, 10) : null;
}

export function fromIsoDate(s: string): Date {
  return new Date(`${s}T00:00:00Z`);
}

export function daysBetween(a: Date, b: Date): number {
  return Math.round((b.getTime() - a.getTime()) / DAY_MS);
}

export interface ScheduleTask {
  plannedStart: Date;
  plannedEnd: Date;
  actualProgressPct: number;
}

/** Inclusive planned duration in days (a one-day task has duration 1). */
export function plannedDuration(t: ScheduleTask): number {
  return Math.max(1, daysBetween(t.plannedStart, t.plannedEnd) + 1);
}

/** Share of the planned window elapsed by the end of asOf, in percent. */
export function plannedProgressPct(t: ScheduleTask, asOf: Date): number {
  const elapsed = daysBetween(t.plannedStart, asOf) + 1;
  return Math.min(100, Math.max(0, (elapsed / plannedDuration(t)) * 100));
}

export function isOverdue(t: ScheduleTask, asOf: Date): boolean {
  return asOf > t.plannedEnd && t.actualProgressPct < 100;
}

export type ProgressStatus = 'complete' | 'on_track' | 'at_risk' | 'behind';

export interface ProgressSummary {
  plannedPct: number;
  actualPct: number;
  variancePct: number; // actual - planned; negative = behind
  status: ProgressStatus;
}

/** Duration-weighted planned vs actual progress over a set of tasks. */
export function summariseProgress(tasks: ScheduleTask[], asOf: Date): ProgressSummary {
  let weight = 0;
  let planned = 0;
  let actual = 0;
  for (const t of tasks) {
    const w = plannedDuration(t);
    weight += w;
    planned += w * plannedProgressPct(t, asOf);
    actual += w * t.actualProgressPct;
  }
  const plannedPct = weight ? planned / weight : 0;
  const actualPct = weight ? actual / weight : 0;
  const variancePct = actualPct - plannedPct;
  let status: ProgressStatus;
  if (tasks.length && actualPct >= 100) status = 'complete';
  else if (variancePct <= -15) status = 'behind';
  else if (variancePct <= -5) status = 'at_risk';
  else status = 'on_track';
  return {
    plannedPct: round1(plannedPct),
    actualPct: round1(actualPct),
    variancePct: round1(variancePct),
    status,
  };
}

function round1(x: number): number {
  return Math.round(x * 10) / 10;
}

export interface Edge {
  predecessorId: string;
  successorId: string;
}

/**
 * Would adding `edge` close a cycle? True when the successor already reaches
 * the predecessor (or they are the same task).
 */
export function createsCycle(edges: Edge[], edge: Edge): boolean {
  if (edge.predecessorId === edge.successorId) return true;
  const next = new Map<string, string[]>();
  for (const e of edges) {
    const list = next.get(e.predecessorId) ?? [];
    list.push(e.successorId);
    next.set(e.predecessorId, list);
  }
  const seen = new Set<string>();
  const stack = [edge.successorId];
  while (stack.length) {
    const id = stack.pop()!;
    if (id === edge.predecessorId) return true;
    if (seen.has(id)) continue;
    seen.add(id);
    stack.push(...(next.get(id) ?? []));
  }
  return false;
}

/** Next free task id in the global T### sequence. */
export function nextTaskId(existing: string[]): string {
  let max = 0;
  for (const id of existing) {
    const m = /^T(\d+)$/.exec(id);
    if (m) max = Math.max(max, Number(m[1]));
  }
  return `T${String(max + 1).padStart(3, '0')}`;
}
