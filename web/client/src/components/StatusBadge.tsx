import type { ProgressStatus } from '../lib/api';
import { STATUS_CLASS, STATUS_LABEL } from '../lib/format';

export function StatusBadge({ status }: { status: ProgressStatus }) {
  return (
    <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[11px] font-semibold ${STATUS_CLASS[status]}`}>
      {STATUS_LABEL[status]}
    </span>
  );
}
