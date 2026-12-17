import type { ProgressStatus } from './api';

export const STATUS_LABEL: Record<ProgressStatus, string> = {
  complete: 'Complete',
  on_track: 'On track',
  at_risk: 'At risk',
  behind: 'Behind',
};

export const STATUS_CLASS: Record<ProgressStatus, string> = {
  complete: 'bg-stone-100 text-stone-600 border-stone-300',
  on_track: 'bg-emerald-50 text-ok border-ok/30',
  at_risk: 'bg-amber-50 text-warn border-warn/40',
  behind: 'bg-red-50 text-bad border-bad/30',
};

const aud = new Intl.NumberFormat('en-AU', { style: 'currency', currency: 'AUD', maximumFractionDigits: 0 });
export function money(n: number): string {
  if (n >= 1e6) return `A$${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)}M`;
  return aud.format(n);
}

const dateFmt = new Intl.DateTimeFormat('en-AU', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
export function date(iso: string | null): string {
  return iso ? dateFmt.format(new Date(`${iso}T00:00:00Z`)) : '—';
}

export function pct(n: number): string {
  return `${Math.round(n)}%`;
}

export function signedPct(n: number): string {
  const r = Math.round(n);
  return `${r > 0 ? '+' : ''}${r} pts`;
}
