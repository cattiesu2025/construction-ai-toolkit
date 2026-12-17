import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { Navigate, NavLink, Route, Routes } from 'react-router-dom';
import { api, tokenStore } from './lib/api';
import { useAuth } from './lib/auth';
import AuditPage from './pages/AuditPage';
import DashboardPage from './pages/DashboardPage';
import LoginPage from './pages/LoginPage';
import ProjectPage from './pages/ProjectPage';
import UsersPage from './pages/UsersPage';

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/" element={<Shell><DashboardPage /></Shell>} />
      <Route path="/projects/:id" element={<Shell><ProjectPage /></Shell>} />
      <Route path="/admin/users" element={<Shell need="users.manage"><UsersPage /></Shell>} />
      <Route path="/admin/audit" element={<Shell need="audit.view"><AuditPage /></Shell>} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

function Shell({ children, need }: { children: ReactNode; need?: string }) {
  const { me, loading, signOut, can } = useAuth();
  const { data: meta } = useQuery({ queryKey: ['meta'], queryFn: api.meta, staleTime: Infinity });
  if (!tokenStore.get()) return <Navigate to="/login" replace />;
  if (loading || !me) return <div className="p-10 text-stone-500">Loading…</div>;
  if (need && !can(need)) return <Navigate to="/" replace />;

  const link = ({ isActive }: { isActive: boolean }) =>
    `block rounded px-3 py-2 text-sm ${isActive ? 'bg-white/10 text-white' : 'text-stone-400 hover:text-white'}`;

  return (
    <div className="flex min-h-screen">
      <aside className="w-56 shrink-0 bg-ink text-stone-300 flex flex-col">
        <div className="px-4 py-5 border-b border-white/10">
          <div className="flex items-center gap-2">
            <span className="h-3 w-3 bg-hivis rotate-45" aria-hidden />
            <span className="font-semibold text-white tracking-tight">Site Control</span>
          </div>
          <div className="mt-1 text-[11px] uppercase tracking-widest text-stone-500">Construction AI Toolkit</div>
        </div>
        <nav className="p-2 space-y-0.5 flex-1">
          <NavLink to="/" end className={link}>Portfolio</NavLink>
          {can('users.manage') && <NavLink to="/admin/users" className={link}>Permissions</NavLink>}
          {can('audit.view') && <NavLink to="/admin/audit" className={link}>Audit log</NavLink>}
        </nav>
        {meta?.asOfDate && (
          <div className="mx-3 mb-3 rounded border border-white/10 px-3 py-2 text-xs text-stone-400">
            Data as of <span className="mono text-stone-200">{meta.asOfDate}</span>
          </div>
        )}
        <div className="border-t border-white/10 p-3 text-sm">
          <div className="text-white">{me.name}</div>
          <div className="text-xs text-stone-500">
            {me.roleName}{me.crew ? ` · ${me.crew}` : ''}
          </div>
          <button onClick={signOut} className="mt-2 text-xs text-stone-400 hover:text-white underline">Sign out</button>
        </div>
      </aside>
      <main className="flex-1 min-w-0">{children}</main>
    </div>
  );
}
