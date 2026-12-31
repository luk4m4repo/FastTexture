import type { KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react';

export interface TabDef {
  id: string;
  label: string;
  icon?: string;
  badge?: ReactNode;
}

interface Props {
  tabs: TabDef[];
  active: string;
  onChange: (id: string) => void;
  ariaLabel: string;
  className?: string;
}

/** Accessible tablist (arrow-key navigable). */
export default function Tabs({ tabs, active, onChange, ariaLabel, className = '' }: Props) {
  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const idx = tabs.findIndex((t) => t.id === active);
    if (idx < 0) return;
    let next = -1;
    if (event.key === 'ArrowRight') next = (idx + 1) % tabs.length;
    if (event.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = tabs.length - 1;
    if (next >= 0) {
      event.preventDefault();
      onChange(tabs[next].id);
    }
  }

  return (
    <div
      className={`tabs ${className}`}
      role="tablist"
      aria-label={ariaLabel}
      onKeyDown={onKeyDown}
    >
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          id={`tab-${tab.id}`}
          aria-selected={tab.id === active}
          aria-controls={`panel-${tab.id}`}
          tabIndex={tab.id === active ? 0 : -1}
          className={`tab ${tab.id === active ? 'is-active' : ''}`}
          onClick={() => onChange(tab.id)}
        >
          {tab.icon && (
            <span className="tab-icon" aria-hidden="true">
              {tab.icon}
            </span>
          )}
          <span>{tab.label}</span>
          {tab.badge}
        </button>
      ))}
    </div>
  );
}
