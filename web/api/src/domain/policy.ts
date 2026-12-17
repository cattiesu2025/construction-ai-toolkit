/**
 * Access policy for the web surface.
 *
 * Users, roles and project/crew scopes come from config/users.json — the same
 * file the Python authz layer (core_tools.authz) reads — so a change made on
 * the Permissions page applies to the Slack bot and MCP server too.
 *
 * AGENT_TOOLS mirrors core_tools.authz.ROLE_TOOLS; it is shown on the
 * Permissions page and is not enforced here (the Python side enforces it).
 * WEB_ACTIONS is the web's own policy for viewing and editing.
 */

export const ROLES = ['admin', 'pm', 'worker'] as const;
export type Role = (typeof ROLES)[number];
export const ALL_PROJECTS = '*';

export interface Principal {
  userId: string;
  name: string;
  role: Role;
  projects: typeof ALL_PROJECTS | ReadonlySet<string>;
  crew: string | null;
}

/** Raw user entry as stored in config/users.json. */
export interface UserEntry {
  id: string;
  name?: string;
  role: string;
  projects: string | string[];
  crew?: string;
  slack_id?: string;
  disabled?: boolean;
  api_key_sha256?: string[];
  [extra: string]: unknown;
}

export const AGENT_TOOLS = [
  'list_projects',
  'get_schedule_data',
  'analyze_progress_gap',
  'get_all_defects',
  'find_defects_by_type',
  'check_compliance',
  'lookup_regulation',
  'forecast_project',
] as const;

export const ROLE_AGENT_TOOLS: Record<Role, ReadonlySet<string>> = {
  admin: new Set(AGENT_TOOLS),
  pm: new Set(AGENT_TOOLS),
  worker: new Set(['list_projects', 'get_schedule_data', 'analyze_progress_gap']),
};

export const WEB_ACTIONS = {
  'project.view': 'View projects in scope',
  'task.progress': 'Update progress on tasks (workers: own crew only)',
  'task.edit': 'Create, edit and delete tasks and dependencies',
  'users.manage': 'Edit users, roles and project scopes',
  'audit.view': 'Read the audit log',
} as const;
export type WebAction = keyof typeof WEB_ACTIONS;

export const ROLE_WEB_ACTIONS: Record<Role, ReadonlySet<WebAction>> = {
  admin: new Set(Object.keys(WEB_ACTIONS) as WebAction[]),
  pm: new Set<WebAction>(['project.view', 'task.progress', 'task.edit']),
  worker: new Set<WebAction>(['project.view', 'task.progress']),
};

export class PolicyError extends Error {}

/** Validate one users.json entry; same rules as core_tools.authz._parse_user. */
export function parseUser(entry: UserEntry): Principal {
  const { id, role } = entry;
  if (!id || !(ROLES as readonly string[]).includes(role)) {
    throw new PolicyError(`Invalid user entry (id/role): ${id ?? '?'}`);
  }
  let projects: Principal['projects'];
  if (entry.projects === ALL_PROJECTS) {
    if (role !== 'admin') throw new PolicyError(`Only admins may have access to all projects: ${id}`);
    projects = ALL_PROJECTS;
  } else if (Array.isArray(entry.projects) && entry.projects.length > 0) {
    projects = new Set(entry.projects);
  } else {
    throw new PolicyError(`User ${id} must list projects (or '*' for admin)`);
  }
  if (role === 'worker' && !entry.crew) throw new PolicyError(`Worker ${id} must have a crew`);
  return { userId: id, name: entry.name ?? id, role: role as Role, projects, crew: entry.crew ?? null };
}

export function can(p: Principal, action: WebAction): boolean {
  return ROLE_WEB_ACTIONS[p.role].has(action);
}

export function canSeeProject(p: Principal, projectId: string): boolean {
  return p.projects === ALL_PROJECTS || p.projects.has(projectId);
}

/** Workers only see their own crew's tasks, as in core_tools.authz.scope_result. */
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
