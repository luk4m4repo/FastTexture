import type { ReactNode } from 'react';

interface Props {
  icon?: string;
  title: string;
  hint?: string;
  action?: ReactNode;
  compact?: boolean;
}

export default function EmptyState({
  icon = '◇',
  title,
  hint,
  action,
  compact = false,
}: Props) {
  return (
    <div className={`empty-state ${compact ? 'compact' : ''}`}>
      <div className="empty-icon" aria-hidden="true">
        {icon}
      </div>
      <p className="empty-title">{title}</p>
      {hint && <p className="empty-hint">{hint}</p>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}
