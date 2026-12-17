import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../lib/api';
import { Page } from './DashboardPage';

const DECISION = { allow: 'text-ok', deny: 'text-bad font-semibold', error: 'text-warn font-semibold' } as Record<string, string>;

export default function AuditPage() {
  const { data = [], refetch, isFetching } = useQuery({ queryKey: ['audit'], queryFn: () => api.audit(300) });
  const [surface, setSurface] = useState('all');
  const [decision, setDecision] = useState('all');
  const surfaces = [...new Set(data.map((e) => e.surface))].sort();
  const rows = data.filter((e) => (surface === 'all' || e.surface === surface) && (decision === 'all' || e.decision === decision));
  const fmt = new Intl.DateTimeFormat('en-AU', { dateStyle: 'short', timeStyle: 'medium' });

  return (
    <Page>
      <header className="mb-4 flex items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Audit log</h1>
          <p className="text-sm text-stone-500">Every decision on every surface — web, Slack bot, MCP server — from <span className="mono">logs/audit.jsonl</span>.</p>
        </div>
        <div className="flex gap-2">
          <select className="input w-auto" value={surface} onChange={(e) => setSurface(e.target.value)}>
            <option value="all">All surfaces</option>
            {surfaces.map((s) => <option key={s}>{s}</option>)}
          </select>
          <select className="input w-auto" value={decision} onChange={(e) => setDecision(e.target.value)}>
            <option value="all">All decisions</option>
            <option value="allow">allow</option>
            <option value="deny">deny</option>
            <option value="error">error</option>
          </select>
          <button className="btn" onClick={() => refetch()} disabled={isFetching}>Refresh</button>
        </div>
      </header>
      <div className="card overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs uppercase tracking-wide text-stone-500 border-b border-line">
            <tr>{['Time', 'Surface', 'User', 'Target', 'Args', 'Decision'].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-line/70">
            {rows.map((e, i) => (
              <tr key={i} className="align-top">
                <td className="px-3 py-1.5 whitespace-nowrap text-xs text-stone-500">{fmt.format(new Date(e.ts))}</td>
                <td className="px-3 py-1.5 text-xs">{e.surface}</td>
                <td className="px-3 py-1.5 mono whitespace-nowrap">{e.user_id ?? '—'}<span className="text-stone-400"> {e.role}</span></td>
                <td className="px-3 py-1.5 mono">{e.target}</td>
                <td className="px-3 py-1.5 mono text-stone-500 max-w-md truncate" title={JSON.stringify(e.args)}>{JSON.stringify(e.args)}</td>
                <td className={`px-3 py-1.5 text-xs ${DECISION[e.decision] ?? ''}`}>
                  {e.decision}{e.reason && <div className="text-stone-500 font-normal">{e.reason}</div>}
                </td>
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={6} className="px-3 py-6 text-center text-stone-500">No events.</td></tr>}
          </tbody>
        </table>
      </div>
    </Page>
  );
}
