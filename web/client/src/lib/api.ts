// Typed client for the NestJS API (/api, proxied by Vite in dev).

export type Role = 'admin' | 'pm' | 'worker';
export type ProgressStatus = 'complete' | 'on_track' | 'at_risk' | 'behind';

export interface Me {
  userId: string;
  name: string;
  role: Role;
  projects: '*' | string[];
  crew: string | null;
  actions: string[];
}

export interface Meta {
  asOfDate: string | null;
  devLogin: boolean;
  roles: Role[];
  webActions: Record<string, string>;
  agentTools: string[];
  matrix: Record<Role, { web: string[]; agent: string[] }>;
}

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
  tasks: Task[];
  dependencies: Dependency[];
  defects: Defect[] | null;
  compliance: Compliance[] | null;
}

export interface UserRow {
  id: string;
  name: string;
  role: Role;
  projects: '*' | string[];
  crew: string | null;
  slackLinked: boolean;
  apiKeys: number;
  disabled: boolean;
}

export interface AuditEvent {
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
  login: (userId: string, apiKey?: string) =>
    request<{ token: string; user: Me }>('POST', '/auth/login', { userId, ...(apiKey ? { apiKey } : {}) }),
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
  users: () => request<{ users: UserRow[]; crews: string[] }>('GET', '/users'),
  createUser: (body: Partial<UserRow>) => request<UserRow>('POST', '/users', body),
  updateUser: (id: string, body: Partial<UserRow>) => request<UserRow>('PATCH', `/users/${id}`, body),
  audit: (limit = 200) => request<AuditEvent[]>('GET', `/audit?limit=${limit}`),
};
