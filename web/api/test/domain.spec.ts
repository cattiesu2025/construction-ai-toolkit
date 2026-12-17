import { canEditTasks, canSeeTask, canUpdateProgress, parseUser, PolicyError } from '../src/domain/policy';
import {
  createsCycle, fromIsoDate, nextTaskId, plannedProgressPct, summariseProgress,
} from '../src/domain/schedule';

const d = fromIsoDate;
const admin = parseUser({ id: 'a', role: 'admin', projects: '*' });
const pm = parseUser({ id: 'p', role: 'pm', projects: ['PRJ-001'] });
const worker = parseUser({ id: 'w', role: 'worker', projects: ['PRJ-001'], crew: 'Alpha Crew' });

describe('parseUser (mirrors core_tools.authz._parse_user)', () => {
  it('rejects "*" scope for non-admins', () => {
    expect(() => parseUser({ id: 'x', role: 'pm', projects: '*' })).toThrow(PolicyError);
  });
  it('requires a crew for workers', () => {
    expect(() => parseUser({ id: 'x', role: 'worker', projects: ['PRJ-001'] })).toThrow(/crew/);
  });
  it('rejects an empty project list and unknown roles', () => {
    expect(() => parseUser({ id: 'x', role: 'pm', projects: [] })).toThrow(PolicyError);
    expect(() => parseUser({ id: 'x', role: 'owner', projects: '*' })).toThrow(PolicyError);
  });
});

describe('web policy', () => {
  const own = { projectId: 'PRJ-001', assignedCrew: 'Alpha Crew' };
  const other = { projectId: 'PRJ-001', assignedCrew: 'Beta Crew' };
  it('admins edit everything, PMs only their projects', () => {
    expect(canEditTasks(admin, 'PRJ-009')).toBe(true);
    expect(canEditTasks(pm, 'PRJ-001')).toBe(true);
    expect(canEditTasks(pm, 'PRJ-002')).toBe(false);
  });
  it('workers update progress on their own crew only and never edit structure', () => {
    expect(canUpdateProgress(worker, own)).toBe(true);
    expect(canUpdateProgress(worker, other)).toBe(false);
    expect(canSeeTask(worker, other)).toBe(false);
    expect(canEditTasks(worker, 'PRJ-001')).toBe(false);
  });
});

describe('schedule maths', () => {
  const t = { plannedStart: d('2024-01-01'), plannedEnd: d('2024-01-10'), actualProgressPct: 0 };
  it('planned progress is the elapsed share of the planned window, clamped', () => {
    expect(plannedProgressPct(t, d('2023-12-01'))).toBe(0);
    expect(plannedProgressPct(t, d('2024-01-05'))).toBe(50);
    expect(plannedProgressPct(t, d('2024-02-01'))).toBe(100);
  });
  it('rolls up duration-weighted and grades the variance', () => {
    const s = summariseProgress([{ ...t, actualProgressPct: 20 }], d('2024-01-05'));
    expect(s).toEqual({ plannedPct: 50, actualPct: 20, variancePct: -30, status: 'behind' });
    expect(summariseProgress([{ ...t, actualProgressPct: 100 }], d('2024-01-05')).status).toBe('complete');
  });
  it('detects cycles, including self-loops', () => {
    const edges = [
      { predecessorId: 'A', successorId: 'B' },
      { predecessorId: 'B', successorId: 'C' },
    ];
    expect(createsCycle(edges, { predecessorId: 'C', successorId: 'A' })).toBe(true);
    expect(createsCycle(edges, { predecessorId: 'A', successorId: 'A' })).toBe(true);
    expect(createsCycle(edges, { predecessorId: 'A', successorId: 'C' })).toBe(false);
  });
  it('allocates the next T### id', () => {
    expect(nextTaskId(['T001', 'T055', 'X9'])).toBe('T056');
    expect(nextTaskId([])).toBe('T001');
  });
});
