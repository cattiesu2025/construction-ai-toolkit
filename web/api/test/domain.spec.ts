import {
  AccessDenied, AGENT_TOOLS, allowedTools, authorizeTool, can, canEditTasks, canSeeTask, canUpdateProgress,
  CREW_UNSAFE, DEFAULT_ROLES, effectivePermissions, PolicyError, principalFor, scopeResult, validateRole,
  validateUser, type Principal, type RoleShape,
} from '../src/domain/policy';
import {
  createsCycle, fromIsoDate, nextTaskId, plannedProgressPct, summariseProgress,
} from '../src/domain/schedule';

const d = fromIsoDate;
const role = (id: string) => DEFAULT_ROLES.find((r) => r.id === id) as RoleShape;
const user = (id: string, over: Partial<{ allProjects: boolean; projects: string[]; crew: string | null }> = {}) =>
  ({ id, name: id, allProjects: false, projects: ['PRJ-001'], crew: null, ...over });
const admin: Principal = principalFor(user('a', { allProjects: true, projects: [] }), role('admin'));
const pm: Principal = principalFor(user('p'), role('pm'));
const worker: Principal = principalFor(user('w', { crew: 'Alpha Crew' }), role('worker'));

const own = { projectId: 'PRJ-001', assignedCrew: 'Alpha Crew' };
const other = { projectId: 'PRJ-001', assignedCrew: 'Beta Crew' };
const elsewhere = { projectId: 'PRJ-002', assignedCrew: 'Alpha Crew' };

describe('validateUser', () => {
  const shape = (over = {}) => ({ allProjects: false, projects: ['PRJ-001'], crew: null, ...over });
  it('only roles that allow it get every project', () => {
    expect(() => validateUser(shape({ allProjects: true, projects: [] }), role('pm'))).toThrow(PolicyError);
    expect(() => validateUser(shape({ allProjects: true, projects: [] }), role('admin'))).not.toThrow();
  });
  it('crew-scoped roles need a crew; everyone needs projects', () => {
    expect(() => validateUser(shape(), role('worker'))).toThrow(/crew/);
    expect(() => validateUser(shape({ projects: [] }), role('pm'))).toThrow(PolicyError);
  });
});

describe('roles as data', () => {
  const custom = (over: Partial<RoleShape> = {}): Omit<RoleShape, 'system'> => ({
    id: 'safety_officer', name: 'Safety officer', crewScoped: false, allProjectsAllowed: false,
    permissions: ['project.view', 'project.risk', 'check_compliance', 'search_regulations'], ...over,
  });

  it('a custom role grants exactly its permissions', () => {
    const p = principalFor(user('s'), { ...custom(), system: false });
    expect(can(p, 'project.risk')).toBe(true);
    expect(can(p, 'task.edit')).toBe(false);
    expect(allowedTools(p)).toEqual(['check_compliance', 'search_regulations']);
    expect(() => authorizeTool(p, 'check_compliance', { project_id: 'PRJ-001' })).not.toThrow();
    expect(() => authorizeTool(p, 'forecast_project', { project_id: 'PRJ-001' })).toThrow("role 'safety_officer'");
  });
  it('the system role holds every permission, whatever is stored', () => {
    expect(effectivePermissions({ system: true, permissions: [] }).size).toBe(7 + AGENT_TOOLS.length);
    expect([...effectivePermissions({ system: false, permissions: ['task.edit', 'made.up'] })]).toEqual(['task.edit']);
  });
  it('crew scoping comes from the role, not its name', () => {
    const p = principalFor(user('l', { crew: 'Alpha Crew' }), { ...custom({ crewScoped: true, permissions: ['project.view'] }), system: false });
    expect(canSeeTask(p, own)).toBe(true);
    expect(canSeeTask(p, other)).toBe(false);
  });
  it('validates ids, names and permission names', () => {
    expect(() => validateRole(custom())).not.toThrow();
    expect(() => validateRole(custom({ id: 'Safety Officer' }))).toThrow(/role id/);
    expect(() => validateRole(custom({ name: ' ' }))).toThrow(/name/);
    expect(() => validateRole(custom({ permissions: ['launch_missiles'] }))).toThrow(/unknown permission/);
  });
  it('refuses crew-unsafe permissions on crew-scoped roles', () => {
    expect(() => validateRole(custom({ crewScoped: true }))).toThrow(/project\.risk.*check_compliance/);
    expect(() => validateRole(custom({ crewScoped: true, allProjectsAllowed: true, permissions: [] }))).toThrow(/all projects/);
    const worker = role('worker');
    expect(() => validateRole(worker)).not.toThrow();
    expect(worker.permissions.filter((x) => x in CREW_UNSAFE)).toEqual([]);
  });
  it('the default roles keep their previous permissions', () => {
    for (const r of DEFAULT_ROLES) expect(() => validateRole(r)).not.toThrow();
    expect(can(pm, 'project.risk') && can(pm, 'task.edit') && !can(pm, 'users.manage')).toBe(true);
    expect(allowedTools(pm)).toHaveLength(10);
  });
});

describe('web policy', () => {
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

describe('agent tool authorization (ported from core_tools.authz)', () => {
  const deny = (p: Principal, tool: string, args: Record<string, unknown>, task?: typeof own | null) =>
    expect(() => authorizeTool(p, tool, args, task)).toThrow(AccessDenied);
  const allow = (p: Principal, tool: string, args: Record<string, unknown>, task?: typeof own | null) =>
    expect(() => authorizeTool(p, tool, args, task)).not.toThrow();

  it('rejects unknown tools and tools outside the role', () => {
    deny(admin, 'drop_tables', {});
    deny(worker, 'get_all_defects', { project_id: 'PRJ-001' });
    deny(worker, 'forecast_project', { project_id: 'PRJ-001' });
    allow(worker, 'search_regulations', { query: 'asbestos' });
  });
  it('checks project scope', () => {
    allow(pm, 'check_compliance', { project_id: 'PRJ-001' });
    deny(pm, 'check_compliance', { project_id: 'PRJ-002' });
    deny(pm, 'check_compliance', {});
    allow(admin, 'forecast_project', { project_id: 'PRJ-999' });
  });
  it('checks task scope, including crew for workers', () => {
    allow(worker, 'analyze_progress_gap', { task_id: 'T001' }, own);
    deny(worker, 'analyze_progress_gap', { task_id: 'T002' }, other);
    deny(pm, 'analyze_progress_gap', { task_id: 'T020' }, elsewhere);
  });
  it('does not reveal whether an out-of-scope task exists', () => {
    expect(() => authorizeTool(pm, 'analyze_progress_gap', { task_id: 'T999' }, null)).toThrow("no access to task 'T999'");
    expect(() => authorizeTool(pm, 'analyze_progress_gap', { task_id: 'T020' }, elsewhere)).toThrow("no access to task 'T020'");
    allow(admin, 'analyze_progress_gap', { task_id: 'T999' }, null); // the tool reports not found
  });
  it('lists the tools a role may use, in a stable order', () => {
    expect(allowedTools(worker)).toEqual([
      'list_projects', 'get_schedule_data', 'analyze_progress_gap', 'search_regulations', 'get_regulation_clause',
    ]);
    expect(allowedTools(admin)).toHaveLength(10);
  });
});

describe('result scoping', () => {
  it('cuts list_projects to the caller', () => {
    const rows = [{ project_id: 'PRJ-001' }, { project_id: 'PRJ-002' }];
    expect(scopeResult(pm, 'list_projects', rows)).toEqual([{ project_id: 'PRJ-001' }]);
    expect(scopeResult(admin, 'list_projects', rows)).toHaveLength(2);
  });
  it("limits a worker's schedule to their crew and recomputes totals", () => {
    const schedule = {
      project_id: 'PRJ-001',
      total_tasks: 3,
      overdue_tasks: 2,
      critical_path_overdue: 2,
      tasks: [
        { task_id: 'T001', crew: 'Alpha Crew', overdue: true, is_critical_path: true },
        { task_id: 'T002', crew: 'Beta Crew', overdue: true, is_critical_path: true },
        { task_id: 'T005', crew: 'Alpha Crew', overdue: false, is_critical_path: true },
      ],
    };
    expect(scopeResult(worker, 'get_schedule_data', schedule)).toMatchObject({
      total_tasks: 2, overdue_tasks: 1, critical_path_overdue: 1, scoped_to_crew: 'Alpha Crew',
    });
    expect(scopeResult(pm, 'get_schedule_data', schedule)).toBe(schedule);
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
