/**
 * The access policy — the only place it is defined.
 *
 * Every surface reaches project data through this service: the web client
 * directly, the MCP server and Slack bot through /api/tools. The AI service
 * computes tool results but never decides who may see them.
 *
 * Three checks, in order (ported from the former core_tools.authz):
 *   1. Authentication  — the caller maps to a known, enabled user.
 *   2. Permission      — the user's role allows the web action / agent tool.
 *   3. Data scope      — project / task arguments fall inside the user's
 *                        projects; workers are further limited to their crew,
 *                        and tool results are filtered to match.
 */

export const ROLES = ['admin', 'pm', 'worker'] as const;
export type Role = (typeof ROLES)[number];

export interface Principal {
  userId: string;
  name: string;
  role: Role;
  /** 'all' = every project (admins only) */
  projects: 'all' | ReadonlySet<string>;
  crew: string | null;
}

// ---------------------------------------------------------------- agent tools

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

export const ROLE_TOOLS: Record<Role, ReadonlySet<AgentTool>> = {
  admin: new Set(AGENT_TOOLS),
  pm: new Set(AGENT_TOOLS),
  // Building-code text is public reference data and safety clauses matter on site.
  worker: new Set<AgentTool>([
    'list_projects', 'get_schedule_data', 'analyze_progress_gap', 'search_regulations', 'get_regulation_clause',
  ]),
};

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

export function isAgentTool(name: string): name is AgentTool {
  return (AGENT_TOOLS as readonly string[]).includes(name);
}

export function allowedTools(p: Principal): AgentTool[] {
  return AGENT_TOOLS.filter((t) => ROLE_TOOLS[p.role].has(t));
}

// ---------------------------------------------------------------- web actions

export const WEB_ACTIONS = {
  'project.view': 'View projects in scope',
  'project.insights': 'See AI risk grading and finish-date forecast',
  'task.progress': 'Update progress on tasks (workers: own crew only)',
  'task.edit': 'Create, edit and delete tasks and dependencies',
  'users.manage': 'Edit users, roles, project scope and API keys',
  'audit.view': 'Read the audit log',
} as const;
export type WebAction = keyof typeof WEB_ACTIONS;

export const ROLE_WEB_ACTIONS: Record<Role, ReadonlySet<WebAction>> = {
  admin: new Set(Object.keys(WEB_ACTIONS) as WebAction[]),
  pm: new Set<WebAction>(['project.view', 'project.insights', 'task.progress', 'task.edit']),
  worker: new Set<WebAction>(['project.view', 'task.progress']),
};

export function can(p: Principal, action: WebAction): boolean {
  return ROLE_WEB_ACTIONS[p.role].has(action);
}

// ---------------------------------------------------------------- data scope

export function canSeeProject(p: Principal, projectId: string): boolean {
  return p.projects === 'all' || p.projects.has(projectId);
}

/** Workers only see their own crew's tasks. */
export function canSeeTask(p: Principal, task: { projectId: string; assignedCrew: string }): boolean {
  if (!canSeeProject(p, task.projectId)) return false;
  return p.role !== 'worker' || task.assignedCrew === p.crew;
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
  if (!ROLE_TOOLS[p.role].has(tool)) throw new AccessDenied(`role '${p.role}' may not call '${tool}'`);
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
  if (p.role === 'worker' && tool === 'get_schedule_data' && isObject(result) && Array.isArray(result.tasks)) {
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
  role: Role;
  allProjects: boolean;
  projects: string[];
  crew: string | null;
}

/** Rules a user record must meet (the DB enforces the first two as CHECKs too). */
export function validateUser(u: UserShape): void {
  if (u.allProjects && u.role !== 'admin') throw new PolicyError('only admins may have access to all projects');
  if (u.role === 'worker' && !u.crew) throw new PolicyError('workers must have a crew');
  if (!u.allProjects && u.projects.length === 0) throw new PolicyError('choose at least one project (or all, for admins)');
}
