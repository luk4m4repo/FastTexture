import { canonicalStatus, statusLabel } from '../util';

const ICONS: Record<string, string> = {
  pending: '○',
  running: '◐',
  needs_review: '!',
  failed: '✕',
  stale: '⌁',
  locked: '🔒',
  done: '✓',
};

interface Props {
  status: unknown;
  className?: string;
  title?: string;
}

/** Colored status pill; canonicalizes loose backend statuses. */
export default function StatusBadge({ status, className = '', title }: Props) {
  const canonical = canonicalStatus(status);
  const known = [
    'pending',
    'running',
    'needs_review',
    'failed',
    'stale',
    'locked',
    'done',
  ].includes(canonical);
  return (
    <span
      className={`badge st-${known ? canonical : 'pending'} ${className}`}
      title={title ?? statusLabel(status)}
    >
      <span className="badge-dot" aria-hidden="true">
        {ICONS[known ? canonical : 'pending']}
      </span>
      {statusLabel(status)}
    </span>
  );
}
