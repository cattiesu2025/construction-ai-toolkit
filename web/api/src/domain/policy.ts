/**
 * The access policy — the only place it is interpreted.
 *
 * Every surface reaches project data through this service: the web client
 * directly, the MCP server and Slack bot through /api/tools. The AI service
 * computes tool results but never decides who may see them.
 *
 * Roles are data (the roles / role_permissions tables, edited on the
 * Permissions page). What each permission means, and which ones are safe for
 * a crew-scoped role, is code: below.
 *
 * Three checks, in order:
 *   1. Authentication  — the caller maps to a known, enabled user.
 *   2. Permission      — the user's role grants the web action / agent tool.
 *   3. Data scope      — project / task arguments fall inside the user's
 *                        projects; crew-scoped roles are further limited to
 *                        their crew, and tool results are filtered to match.
 */

/** The built-in role: always holds every permission and cannot be edited. */
export const SYSTEM_ROLE = 'admin';

export interface Principal {
  userId: string;
  name: string;
  role: string;
  roleName: string;
  /** sees and updates only `crew`'s tasks */
  crewScoped: boolean;
  permissions: ReadonlySet<Permission>;
  /** 'all' = every project (roles with allProjectsAllowed only) */
  projects: 'all' | ReadonlySet<string>;
  crew: string | null;
}

// ---------------------------------------------------------------- permissions

export const AGENT_TOOLS = [
  'list_projects',
  'get_schedule_data',
  'analyze_progress_gap',
  'get_all_defects',
  'find_defects_by_type',
  'check_compliance',
  'lookup_regulation',
  'forecast_project',
  'search_regulations',
  'get_regulation_clause',
] as const;
export type AgentTool = (typeof AGENT_TOOLS)[number];

/** How each tool's arguments are scoped. null = reference data, no project scope. */
export const TOOL_SCOPE: Record<AgentTool, 'project' | 'task' | 'result' | null> = {
  list_projects: 'result', // no arguments; the result is cut to the user's projects
  get_schedule_data: 'project',
  analyze_progress_gap: 'task',
  get_all_defects: 'project',
  find_defects_by_type: 'project',
  check_compliance: 'project',
  lookup_regulation: null,
  forecast_project: 'project',
  search_regulations: null,
  get_regulation_clause: null,
};

export const WEB_ACTIONS = {
  'project.view': 'View projects in scope',
  'project.risk': 'See defects and compliance',
  'project.insights': 'See AI risk grading and finish-date forecast',
  'task.progress': 'Update progress on tasks (crew-scoped roles: own crew only)',
  'task.edit': 'Create, edit and delete tasks and dependencies',
  'users.manage': 'Edit users, roles, project scope and API keys',
  'audit.view': 'Read the audit log',
} as const;
export type WebAction = keyof typeof WEB_ACTIONS;

export type Permission = WebAction | AgentTool;
export const PERMISSIONS: readonly Permission[] = [...(Object.keys(WEB_ACTIONS) as WebAction[]), ...AGENT_TOOLS];

export function isPermission(name: string): name is Permission {
  return (PERMISSIONS as readonly string[]).includes(name);
}

export function isAgentTool(name: string): name is AgentTool {
  return (AGENT_TOOLS as readonly string[]).includes(name);
}

/**
 * Permissions a crew-scoped role may not hold, and why: their results cover
 * every crew on a project and cannot be cut down to one.
 */
export const CREW_UNSAFE: Partial<Record<Permission, string>> = {
  'project.risk': 'defects and compliance are recorded per project, not per crew',
  'project.insights': "the forecast and its drivers cover every crew's tasks",
  'task.edit': "editing the plan and dependencies touches other crews' tasks",
  'users.manage': 'manages every user',
  'audit.view': "the audit log shows everyone's activity",
  get_all_defects: 'defects are recorded per project, not per crew',
  find_defects_by_type: 'defects are recorded per project, not per crew',
  check_compliance: 'compliance is recorded per project, not per crew',
  forecast_project: "the forecast covers every crew's tasks",
};

// ---------------------------------------------------------------- roles

export interface RoleShape {
  id: string;
  name: string;
  crewScoped: boolean;
  allProjectsAllowed: boolean;
  system: boolean;
  /** as stored; ignored for the system role */
  permissions: readonly string[];
}

/** What a role actually grants: the system role gets everything, unknown names are dropped. */
export function effectivePermissions(role: Pick<RoleShape, 'system' | 'permissions'>): Set<Permission> {
  return new Set(role.system ? PERMISSIONS : role.permissions.filter(isPermission));
}

/** The roles the first migration creates (kept in step with it; used by tests). */
export const DEFAULT_ROLES: readonly RoleShape[] = [
  { id: 'admin', name: 'Admin', crewScoped: false, allProjectsAllowed: true, system: true, permissions: [] },
  {
    id: 'pm', name: 'Project manager', crewScoped: false, allProjectsAllowed: false, system: false,
    permissions: ['project.view', 'project.insights', 'project.risk', 'task.progress', 'task.edit', ...AGENT_TOOLS],
  },
  {
    id: 'worker', name: 'Worker', crewScoped: true, allProjectsAllowed: false, system: false,
    permissions: ['project.view', 'task.progress', 'list_projects', 'get_schedule_data', 'analyze_progress_gap',
      'search_regulations', 'get_regulation_clause'],
  },
];

export function principalFor(
  user: { id: string; name: string; allProjects: boolean; projects: readonly string[]; crew: string | null },
  role: RoleShape,
): Principal {
  return {
    userId: user.id,
    name: user.name,
    role: role.id,
    roleName: role.name,
    crewScoped: role.crewScoped,
    permissions: effectivePermissions(role),
    projects: user.allProjects && role.allProjectsAllowed ? 'all' : new Set(user.projects),
    crew: user.crew,
  };
}

export const ROLE_ID = /^[a-z][a-z0-9_]{1,31}$/;

/** Rules a role definition must meet before it is saved. */
export function validateRole(r: Omit<RoleShape, 'system'>): void {
  if (!ROLE_ID.test(r.id)) throw new PolicyError('role id: 2-32 lowercase letters, digits or _, starting with a letter');
  if (!r.name.trim()) throw new PolicyError('role name is required');
  const unknown = r.permissions.filter((x) => !isPermission(x));
  if (unknown.length) throw new PolicyError(`unknown permission(s): ${unknown.join(', ')}`);
  if (r.crewScoped && r.allProjectsAllowed) throw new PolicyError('a crew-scoped role cannot span all projects');
  if (r.crewScoped) {
    const unsafe = r.permissions.filter((x) => CREW_UNSAFE[x as Permission]);
    if (unsafe.length) {
      throw new PolicyError(`not allowed for a crew-scoped role: ${unsafe
        .map((x) => `${x} (${CREW_UNSAFE[x as Permission]})`).join('; ')}`);
    }
  }
}

// ---------------------------------------------------------------- checks

export function can(p: Principal, action: WebAction): boolean {
  return p.permissions.has(action);
}

export function allowedTools(p: Principal): AgentTool[] {
  return AGENT_TOOLS.filter((t) => p.permissions.has(t));
}

export function canSeeProject(p: Principal, projectId: string): boolean {
  return p.projects === 'all' || p.projects.has(projectId);
}

/** Crew-scoped roles only see their own crew's tasks. */
export function canSeeTask(p: Principal, task: { projectId: string; assignedCrew: string }): boolean {
  if (!canSeeProject(p, task.projectId)) return false;
  return !p.crewScoped || task.assignedCrew === p.crew;
}

export function canEditTasks(p: Principal, projectId: string): boolean {
  return can(p, 'task.edit') && canSeeProject(p, projectId);
}

export function canUpdateProgress(p: Principal, task: { projectId: string; assignedCrew: string }): boolean {
  return can(p, 'task.progress') && canSeeTask(p, task);
}

// ---------------------------------------------------------------- tool calls

export class AccessDenied extends Error {}

/**
 * Raise AccessDenied unless `p` may call `tool` with `args`.
 * `task` is the task named by a task-scoped call (null when it does not exist).
 */
export function authorizeTool(
  p: Principal,
  tool: string,
  args: Record<string, unknown>,
  task?: { projectId: string; assignedCrew: string } | null,
): asserts tool is AgentTool {
  if (!isAgentTool(tool)) throw new AccessDenied(`unknown tool '${tool}'`);
  if (!p.permissions.has(tool)) throw new AccessDenied(`role '${p.role}' may not call '${tool}'`);
  const scope = TOOL_SCOPE[tool];
  if (scope === 'project') {
    const id = args.project_id;
    if (typeof id !== 'string' || !canSeeProject(p, id)) throw new AccessDenied(`no access to project '${String(id)}'`);
  } else if (scope === 'task') {
    const id = args.task_id;
    if (typeof id !== 'string') throw new AccessDenied('task_id required');
    if (!task) {
      if (p.projects === 'all') return; // let the tool report "not found"
      // Same message as a scope failure: don't reveal whether the task exists.
      throw new AccessDenied(`no access to task '${id}'`);
    }
    if (!canSeeTask(p, task)) throw new AccessDenied(`no access to task '${id}'`);
  }
}

type Json = Record<string, unknown>;

/** Filter a tool result down to what the principal may see. */
export function scopeResult(p: Principal, tool: AgentTool, result: unknown): unknown {
  if (tool === 'list_projects' && Array.isArray(result)) {
    return result.filter((r) => canSeeProject(p, String((r as Json).project_id)));
  }
  if (p.crewScoped && tool === 'get_schedule_data' && isObject(result) && Array.isArray(result.tasks)) {
    const tasks = (result.tasks as Json[]).filter((t) => t.crew === p.crew);
    // Recompute aggregates so totals don't leak other crews' data.
    return {
      ...result,
      tasks,
      total_tasks: tasks.length,
      overdue_tasks: tasks.filter((t) => t.overdue).length,
      critical_path_overdue: tasks.filter((t) => t.overdue && t.is_critical_path).length,
      scoped_to_crew: p.crew,
    };
  }
  return result;
}

export function resultSize(result: unknown): number | null {
  if (Array.isArray(result)) return result.length;
  if (isObject(result) && Array.isArray(result.tasks)) return result.tasks.length;
  return null;
}

function isObject(v: unknown): v is Json {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

// ---------------------------------------------------------------- user records

export class PolicyError extends Error {}

export interface UserShape {
  allProjects: boolean;
  projects: string[];
  crew: string | null;
}

/** Rules a user record must meet, given its role. */
export function validateUser(u: UserShape, role: Pick<RoleShape, 'id' | 'crewScoped' | 'allProjectsAllowed'>): void {
  if (u.allProjects && !role.allProjectsAllowed) {
    throw new PolicyError(`role '${role.id}' cannot have access to all projects`);
  }
  if (role.crewScoped && !u.crew) throw new PolicyError(`role '${role.id}' is crew-scoped: choose a crew`);
  if (!u.allProjects && u.projects.length === 0) throw new PolicyError('choose at least one project');
}
