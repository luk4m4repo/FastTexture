import { useEffect, useMemo, useRef, useState } from 'react';
import EmptyState from './EmptyState';

export interface NormalizedLog {
  ts: string;
  level: string;
  message: string;
  node?: string;
}

function normalize(entry: unknown): NormalizedLog | null {
  if (entry == null) return null;
  if (typeof entry === 'string') {
    return { ts: '', level: 'info', message: entry };
  }
  if (typeof entry === 'object') {
    const rec = entry as Record<string, unknown>;
    const message =
      (typeof rec.message === 'string' && rec.message) ||
      (typeof rec.msg === 'string' && rec.msg) ||
      (typeof rec.text === 'string' && rec.text) ||
      (typeof rec.event === 'string' && rec.event) ||
      '';
    if (!message && rec.level == null) return null;
    const ts =
      (typeof rec.ts === 'string' && rec.ts) ||
      (typeof rec.time === 'string' && rec.time) ||
      (typeof rec.timestamp === 'string' && rec.timestamp) ||
      '';
    const level =
      (typeof rec.level === 'string' && rec.level) ||
      (typeof rec.severity === 'string' && rec.severity) ||
      'info';
    const node =
      (typeof rec.node === 'string' && rec.node) ||
      (typeof rec.stage === 'string' && rec.stage) ||
      undefined;
    return { ts, level, message, node };
  }
  return null;
}

interface Props {
  logs: unknown[];
  maxHeight?: number;
  emptyTitle?: string;
}

/** Scrollable log stream with a level filter; plain React text only. */
export default function LogList({
  logs,
  maxHeight = 320,
  emptyTitle = 'No log output yet',
}: Props) {
  const [filter, setFilter] = useState('');
  const [level, setLevel] = useState<'all' | 'error' | 'warn' | 'info'>('all');
  const bottomRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const entries = useMemo(
    () => logs.map(normalize).filter((e): e is NormalizedLog => e !== null),
    [logs],
  );

  const visible = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return entries.filter((e) => {
      const lv = e.level.toLowerCase();
      if (level === 'error' && !/error|fail|exception/.test(lv)) return false;
      if (level === 'warn' && !/warn/.test(lv)) return false;
      if (level === 'info' && /error|fail|exception/.test(lv)) return false;
      if (needle && !`${e.message} ${e.node ?? ''}`.toLowerCase().includes(needle))
        return false;
      return true;
    });
  }, [entries, filter, level]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const nearBottom =
      el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    if (nearBottom) bottomRef.current?.scrollIntoView({ block: 'end' });
  }, [visible.length]);

  if (entries.length === 0) {
    return <EmptyState icon="≡" title={emptyTitle} hint="Progress events stream in here while a run executes." />;
  }

  return (
    <div className="loglist">
      <div className="loglist-toolbar">
        <label className="visually-hidden" htmlFor="log-filter">
          Filter log lines
        </label>
        <input
          id="log-filter"
          className="input input-sm"
          type="search"
          placeholder="Filter logs…"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <div className="seg" role="group" aria-label="Log level">
          {(['all', 'error', 'warn', 'info'] as const).map((lv) => (
            <button
              key={lv}
              type="button"
              className={level === lv ? 'is-active' : ''}
              aria-pressed={level === lv}
              onClick={() => setLevel(lv)}
            >
              {lv}
            </button>
          ))}
        </div>
        <span className="loglist-count">
          {visible.length}/{entries.length}
        </span>
      </div>

      <div
        className="loglist-body"
        ref={scrollRef}
        style={{ maxHeight }}
        tabIndex={0}
        role="log"
        aria-label="Run logs"
      >
        {visible.length === 0 && (
          <p className="loglist-none">No lines match this filter.</p>
        )}
        {visible.map((entry, i) => {
          const lv = entry.level.toLowerCase();
          const cls = /error|fail|exception/.test(lv)
            ? 'err'
            : /warn/.test(lv)
              ? 'warn'
              : 'info';
          return (
            <div key={i} className={`logline ${cls}`}>
              {entry.ts && <span className="log-ts">{entry.ts}</span>}
              <span className="log-level">{entry.level}</span>
              {entry.node && <span className="log-node">{entry.node}</span>}
              <span className="log-msg">{entry.message}</span>
            </div>
          );
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
