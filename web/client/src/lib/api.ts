// Typed client for the NestJS API (/api, proxied by Vite in dev).

/** A role id, e.g. "pm" or a custom "safety_officer" (roles are data: GET /roles). */
export type Role = string;
export type ProgressStatus = 'complete' | 'on_track' | 'at_risk' | 'behind';

export interface Me {
  userId: string;
  name: string;
  role: Role;
  roleName: string;
  crewScoped: boolean;
  projects: '*' | string[];
  crew: string | null;
  actions: string[];
  agentTools: string[];
}

export interface Meta {
  asOfDate: string | null;
  devLogin: boolean;
}

export interface RoleRow {
  id: string;
  name: string;
  description: string;
  crewScoped: boolean;
  allProjectsAllowed: boolean;
  /** built-in admin: every permission, not editable */
  system: boolean;
  permissions: string[];
  userCount: number;
}

export interface RolesResponse {
  roles: RoleRow[];
  webActions: Record<string, string>;
  agentTools: string[];
  /** permission → why a crew-scoped role may not hold it */
  crewUnsafe: Record<string, string>;
}

export type RoleUpdate = Partial<Pick<RoleRow, 'name' | 'description' | 'crewScoped' | 'allProjectsAllowed' | 'permissions'>>;

export interface Progress {
  plannedPct: number;
  actualPct: number;
  variancePct: number;
  status: ProgressStatus;
}

export interface ProjectSummary {
  projectId: string;
  projectName: string;
  client: string;
  city: string;
  location: string;
  projectType: string;
  projectManager: string;
  startDate: string;
  plannedEndDate: string;
  budgetAud: number;
  taskCount: number;
  completedTasks: number;
  overdueTasks: number;
  criticalOverdue: number;
  openDefects: Record<string, number> | null;
  compliance: Record<string, number> | null;
  progress: Progress;
  canEdit: boolean;
}

export interface Task {
  taskId: string;
  projectId: string;
  taskName: string;
  taskType: string;
  plannedStart: string;
  plannedEnd: string;
  actualStart: string | null;
  actualEnd: string | null;
  actualProgressPct: number;
  plannedProgressPct: number;
  assignedCrew: string;
  location: string;
  isCriticalPath: boolean;
  notes: string | null;
  overdue: boolean;
  canEdit: boolean;
  canUpdateProgress: boolean;
}

export interface Dependency {
  predecessorId: string;
  successorId: string;
}

export interface Defect {
  defectId: string;
  taskId: string | null;
  defectType: string;
  severity: string;
  status: string;
  description: string;
  reportedDate: string;
  costToFixAud: number;
}

export interface Compliance {
  complianceId: string;
  regulationCode: string;
  regulationName: string;
  category: string;
  status: string;
  dueDate: string;
  responsibleParty: string;
}

export interface ProjectDetail extends Omit<ProjectSummary, 'taskCount' | 'completedTasks' | 'overdueTasks' | 'criticalOverdue' | 'openDefects' | 'compliance'> {
  asOfDate: string;
  scopedToCrew: string | null;
  canSeeInsights: boolean;
  tasks: Task[];
  dependencies: Dependency[];
  defects: Defect[] | null;
  compliance: Compliance[] | null;
}

export interface Finding {
  source: string;
  severity: string;
  rule: string;
  summary: string;
  task_id: string | null;
}

export interface Insights {
  assessment: {
    severity: string;
    should_alert: boolean;
    planned_finish: string | null;
    forecast_finish: string | null;
    project_slip_days: number | null;
    critical_path: string[];
    findings: Finding[];
  };
  forecast: {
    project_finish: { p10: string; p50: string; p80: string; p90: string };
    planned_finish: string;
    prob_finish_by_planned: number;
    prob_late_beyond_tolerance: number;
    late_tolerance_days: number;
    runs: number;
    method: string;
    drivers: { task_id: string; task_name: string; status: string; finish_p50: string; criticality_index: number }[];
  } | null;
}

export interface ApiKeyRow {
  id: number;
  label: string | null;
  createdAt: string;
  lastUsedAt: string | null;
  revoked: boolean;
}

export interface UserRow {
  id: string;
  name: string;
  role: Role;
  projects: '*' | string[];
  crew: string | null;
  slackId: string | null;
  disabled: boolean;
  apiKeys: ApiKeyRow[];
}

export interface UserUpdate {
  id?: string;
  name?: string;
  role?: Role;
  allProjects?: boolean;
  projects?: string[];
  crew?: string | null;
  slackId?: string | null;
  disabled?: boolean;
}

export interface AuditEvent {
  id: number;
  ts: string;
  surface: string;
  user_id: string | null;
  role: string | null;
  action: string;
  target: string;
  args: Record<string, unknown>;
  decision: 'allow' | 'deny' | 'error';
  reason: string | null;
}

const TOKEN_KEY = 'site-control-token';
export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const token = tokenStore.get();
  const res = await fetch(`/api${path}`, {
    method,
    headers: {
      ...(body !== undefined ? { 'content-type': 'application/json' } : {}),
      ...(token ? { authorization: `Bearer ${token}` } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && token) {
    tokenStore.clear();
    window.location.assign('/login');
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const msg = Array.isArray(data?.message) ? data.message.join('; ') : data?.message ?? res.statusText;
    throw new ApiError(res.status, msg);
  }
  return data as T;
}

export const api = {
  meta: () => request<Meta>('GET', '/meta'),
  devUsers: () => request<{ id: string; name: string; role: Role }[]>('GET', '/auth/dev-users'),
  devLogin: (userId: string) => request<{ token: string; user: Me }>('POST', '/auth/dev-login', { userId }),
  login: (apiKey: string) => request<{ token: string; user: Me }>('POST', '/auth/login', { apiKey }),
  insights: (id: string) => request<Insights>('GET', `/projects/${id}/insights`),
  me: () => request<Me>('GET', '/auth/me'),
  projects: () => request<ProjectSummary[]>('GET', '/projects'),
  project: (id: string) => request<ProjectDetail>('GET', `/projects/${id}`),
  createTask: (projectId: string, body: Partial<Task>) => request<Task>('POST', `/projects/${projectId}/tasks`, body),
  updateTask: (taskId: string, body: Partial<Task>) => request<Task>('PATCH', `/tasks/${taskId}`, body),
  deleteTask: (taskId: string) => request<{ deleted: string }>('DELETE', `/tasks/${taskId}`),
  addDependency: (projectId: string, dep: Dependency) =>
    request<Dependency>('POST', `/projects/${projectId}/dependencies`, dep),
  removeDependency: (projectId: string, dep: Dependency) =>
    request<{ deleted: boolean }>('DELETE', `/projects/${projectId}/dependencies/${dep.predecessorId}/${dep.successorId}`),
  users: () =>
    request<{ users: UserRow[]; crews: string[]; projects: { projectId: string; projectName: string }[] }>('GET', '/users'),
  createUser: (body: UserUpdate) => request<UserRow>('POST', '/users', body),
  updateUser: (id: string, body: UserUpdate) => request<UserRow>('PATCH', `/users/${id}`, body),
  issueApiKey: (id: string, label?: string) =>
    request<{ id: number; key: string }>('POST', `/users/${id}/api-keys`, label ? { label } : {}),
  roles: () => request<RolesResponse>('GET', '/roles'),
  createRole: (body: RoleUpdate & { id: string; name: string }) => request<RoleRow>('POST', '/roles', body),
  updateRole: (id: string, body: RoleUpdate) => request<RoleRow>('PATCH', `/roles/${id}`, body),
  deleteRole: (id: string) => request<{ deleted: string }>('DELETE', `/roles/${id}`),
  revokeApiKey: (id: string, keyId: number) => request<{ revoked: number }>('DELETE', `/users/${id}/api-keys/${keyId}`),
  audit: (filter: { surface?: string; decision?: string } = {}, limit = 300) => {
    const q = new URLSearchParams({ limit: String(limit) });
    if (filter.surface) q.set('surface', filter.surface);
    if (filter.decision) q.set('decision', filter.decision);
    return request<AuditEvent[]>('GET', `/audit?${q}`);
  },
};
