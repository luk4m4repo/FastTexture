import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import ActionButton from '../components/ActionButton';
import EmptyState from '../components/EmptyState';
import RunGraph from '../components/RunGraph';
import StatusBadge from '../components/StatusBadge';
import { api } from '../api';
import { useStore, shouldAutoRefresh } from '../store';
import type { Run } from '../types';
import { canonicalStatus, fmtCost, fmtTime, nextStepLabel, totalCost } from '../util';
import Inspector from './Inspector';
import PreviewPanel from './PreviewPanel';

/* ------------------------------------------------------------------ */
/* left rail: runs + version history                                   */
/* ------------------------------------------------------------------ */

function LeftRail({ run }: { run: Run | null }) {
  const runs = useStore((s) => s.runs);
  const loadRuns = useStore((s) => s.loadRuns);
  const navigate = useNavigate();
  const setPreviewTab = useStore((s) => s.setPreviewTab);
  const setFocusVersion = useStore((s) => s.setFocusVersion);
  const focusVersion = useStore((s) => s.focusVersion);

  useEffect(() => {
    if (runs.length === 0) void loadRuns();
  }, [runs.length, loadRuns]);

  const versions = run?.bake_versions ?? [];

  return (
    <aside className="wb-left" aria-label="Run and version history">
      <section className="rail-section">
        <h2>Runs</h2>
        <div className="rail-list">
          {runs.length === 0 && <p className="muted rail-empty">No other runs.</p>}
          {runs.map((r) => {
            const active = run?.id === r.id;
            const status = canonicalStatus(r.status);
            return (
              <button
                key={r.id}
                type="button"
                className={`rail-item ${active ? 'is-active' : ''}`}
                onClick={() => !active && navigate(`/run/${r.id}`)}
                aria-current={active ? 'true' : undefined}
              >
                <span className={`rail-dot st-${status}`} aria-hidden="true" />
                <span className="rail-name">{r.name || r.id}</span>
                <span className="rail-meta">{fmtTime(r.updated_at ?? r.created_at)}</span>
              </button>
            );
          })}
        </div>
      </section>

      <section className="rail-section">
        <h2>Versions</h2>
        <div className="rail-list">
          <button
            type="button"
            className={`rail-item ${focusVersion === null ? 'is-active' : ''}`}
            onClick={() => {
              setPreviewTab('compare');
              setFocusVersion(null);
            }}
          >
            <span className="rail-dot st-done" aria-hidden="true" />
            <span className="rail-name">Latest preview</span>
            <span className="rail-meta">live</span>
          </button>

          {versions.length === 0 && (
            <p className="muted rail-empty">
              Bake versions accumulate here as the surface bake re-runs.
            </p>
          )}

          {versions.map((v, i) => {
            const id = `v${i}`;
            const label =
              (typeof v.name === 'string' && v.name) ||
              (typeof v.label === 'string' && v.label) ||
              (typeof v.version === 'string' && v.version) ||
              `bake ${i + 1}`;
            return (
              <button
                key={id}
                type="button"
                className={`rail-item ${focusVersion === id ? 'is-active' : ''}`}
                onClick={() => {
                  setPreviewTab('compare');
                  setFocusVersion(id);
                }}
              >
                <span className="rail-dot st-pending" aria-hidden="true" />
                <span className="rail-name">{label}</span>
                <span className="rail-meta">{fmtTime(v.created_at)}</span>
              </button>
            );
          })}
        </div>
      </section>
    </aside>
  );
}

/* ------------------------------------------------------------------ */
/* workbench                                                           */
/* ------------------------------------------------------------------ */

export default function Workbench() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();

  const run = useStore((s) => s.run);
  const runLoading = useStore((s) => s.runLoading);
  const runError = useStore((s) => s.runError);
  const loadRun = useStore((s) => s.loadRun);
  const refreshRun = useStore((s) => s.refreshRun);
  const clearRun = useStore((s) => s.clearRun);
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectNode = useStore((s) => s.selectNode);
  const runAction = useStore((s) => s.runAction);
  const pushToast = useStore((s) => s.pushToast);
  const actionBusy = useStore((s) => s.actionBusy);
  const liveEvents = useStore((s) => s.liveEvents);

  const [nextBusy, setNextBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const centerRef = useRef<HTMLDivElement>(null);
  const [split, setSplit] = useState(50);

  const busyLabel = actionBusy ?? run?.active_action ?? null;
  const activeAfter = run?.active_action_events_after ?? 0;
  const live = shouldAutoRefresh(run) || Boolean(run?.active_action);
  const liveRef = useRef(live);
  liveRef.current = live;

  /* ---- load on entry -------------------------------------------- */
  useEffect(() => {
    if (id) void loadRun(id);
    return () => clearRun();
  }, [id, loadRun, clearRun]);

  /* ---- SSE progress stream -------------------------------------- */
  useEffect(() => {
    if (!id) return;
    let lastRefresh = 0;
    const replayingActiveAction = activeAfter > 0;
    // Ignore replayed historical events; run.logs already contains them.
    const connectedAt = Date.now() / 1000 - 1;
    const seen = new Set<string>();
    const source = api.events(id, (data) => {
      // SSE payload: {ts, type, data:{message, level, at, ...}}. Append log
      // events to the live stream (plain text only, never HTML).
      let text = '';
      let node: string | undefined;
      let level = 'info';
      let tsSec: number | undefined;
      try {
        const parsed = JSON.parse(data) as Record<string, unknown>;
        const rawInner = parsed.data;
        const inner =
          rawInner && typeof rawInner === 'object'
            ? (rawInner as Record<string, unknown>)
            : {};
        if (typeof parsed.ts === 'number') tsSec = parsed.ts;
        const eventType = typeof parsed.type === 'string' ? parsed.type : '';
        if (eventType === 'log' || eventType === 'progress') {
          text =
            (typeof inner.message === 'string' && inner.message) ||
            (typeof parsed.message === 'string' && parsed.message) ||
            '';
        }
        if (typeof inner.level === 'string') level = inner.level;
        else if (typeof parsed.level === 'string') level = parsed.level;
        if (typeof inner.node === 'string') node = inner.node;
        else if (typeof parsed.node === 'string') node = parsed.node;
      } catch {
        // Plain-text custom event: keep only if it has useful text.
        text = data.startsWith('{') ? '' : data;
      }
      if (text && (replayingActiveAction || tsSec == null || tsSec >= connectedAt)) {
        // Dedupe across SSE reconnects (browser EventSource retries the same URL).
        const key = `${tsSec ?? ''}|${text}`;
        if (seen.has(key)) return;
        seen.add(key);
        const entry = {
          ts: new Date((tsSec ?? Date.now() / 1000) * 1000).toISOString(),
          level,
          message: text,
          node,
        };
        useStore.setState((s) => ({
          liveEvents: [...s.liveEvents, entry].slice(-300),
        }));
      }
      const now = Date.now();
      if (now - lastRefresh > 2500) {
        lastRefresh = now;
        void useStore.getState().refreshRun();
      }
    }, activeAfter);
    return () => source?.close();
  }, [id, activeAfter]);

  const serverActive = Boolean(run?.active_action);
  const prevServerActive = useRef(false);
  useEffect(() => {
    if (prevServerActive.current && !serverActive && !actionBusy) {
      useStore.setState({ liveEvents: [] });
    }
    prevServerActive.current = serverActive;
  }, [serverActive, actionBusy]);

  /* ---- polling while live ---------------------------------------- */
  useEffect(() => {
    if (!live || !id) return;
    const t = window.setInterval(() => {
      if (liveRef.current) void refreshRun();
    }, 4000);
    return () => window.clearInterval(t);
  }, [live, id, refreshRun]);

  /* ---- manual refresh -------------------------------------------- */
  const manualRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await refreshRun();
    } finally {
      setRefreshing(false);
    }
  }, [refreshRun]);

  async function nextStep() {
    if (!run) return;
    setNextBusy(true);
    try {
      await runAction(run.id, { action: 'next' }, { successMessage: 'Step advanced.' });
    } finally {
      setNextBusy(false);
    }
  }

  async function retryAllViews() {
    if (!run) return;
    const count = (run.views ?? []).length;
    const budget =
      run.budget && typeof run.budget === 'object' ? run.budget : null;
    const left =
      budget && typeof budget.max_paid_calls === 'number' && typeof budget.paid_calls === 'number'
        ? budget.max_paid_calls - budget.paid_calls
        : null;
    if (
      !window.confirm(
        `Regenerate all ${count} views now?\n\nEach view is a new paid image call` +
          (left != null ? ` (up to ${count} calls; ${left} left in budget)` : '') +
          '. Locked views are skipped.',
      )
    ) {
      return;
    }
    await runAction(run.id, { action: 'retry_all_views' }, { successMessage: 'All views regenerated.' });
  }

  if (!id) {
    return (
      <div className="page">
        <EmptyState
          icon="◇"
          title="No run selected"
          hint="Pick a run from the dashboard."
          action={
            <ActionButton variant="primary" onClick={() => navigate('/')}>
              Back to runs
            </ActionButton>
          }
        />
      </div>
    );
  }

  if (runError && !run) {
    return (
      <div className="page">
        <div className="banner error" role="alert">
          <span>Could not load run: {runError}</span>
          <ActionButton size="sm" onClick={() => void loadRun(id)}>
            Retry
          </ActionButton>
        </div>
        <div className="empty-actions">
          <ActionButton onClick={() => navigate('/')}>Back to runs</ActionButton>
        </div>
      </div>
    );
  }

  if (!run) {
    return (
      <div className="page" aria-busy="true">
        <div className="wb-skeleton">
          <div className="sk sk-line" />
          <div className="sk sk-block" />
          <div className="sk sk-line short" />
        </div>
        <p className="muted">{runLoading ? 'Loading run…' : 'Waiting for run data…'}</p>
      </div>
    );
  }

  const status = canonicalStatus(run.status);
  const cost = totalCost(run);
  const nextLabel = nextStepLabel(run);
  const hasViews = (run.views ?? []).length > 0;

  return (
    <div className="workbench">
      {/* ---- top bar --------------------------------------------- */}
      <div className="wb-bar">
        <button type="button" className="icon-btn" aria-label="Back to runs" onClick={() => navigate('/')}>
          ←
        </button>

        <div className="wb-title">
          <h1>{run.name || 'Untitled run'}</h1>
          <StatusBadge status={run.status} />
          {live && (
            <span className="live-pill" title="Auto-refreshing while the run is active">
              <span className="live-dot" aria-hidden="true" /> live
            </span>
          )}
        </div>

        <div className="wb-next" aria-live="polite">
          <span className="wb-next-label">next</span>
          <span className="wb-next-text">{run.next_action || 'no pending action'}</span>
        </div>

        <div className="wb-bar-actions">
          {cost != null && (
            <span className="wb-cost" title="Total paid so far">
              {fmtCost(cost)}
            </span>
          )}
          <ActionButton
            size="sm"
            variant="ghost"
            icon="⟳"
            busy={refreshing}
            onClick={() => void manualRefresh()}
          >
            Refresh
          </ActionButton>
          {hasViews && (
            <ActionButton
              size="sm"
              busy={Boolean(busyLabel)}
              disabled={Boolean(busyLabel) || !['views', 'pbr', 'bake', 'coverage', 'package', 'share', 'done'].includes(status)}
              title="Regenerate every unlocked view now (one paid image call per view). Also available in Views panel."
              onClick={() => void retryAllViews()}
            >
              ↻ Retry all views
            </ActionButton>
          )}
          <ActionButton
            variant="primary"
            busy={nextBusy || Boolean(busyLabel)}
            disabled={!run.next_action || Boolean(busyLabel)}
            title={
              run.next_action
                ? `Run the next step: ${run.next_action}`
                : 'No pending action right now.'
            }
            onClick={() => void nextStep()}
          >
            ▶ {nextLabel}
          </ActionButton>
        </div>
      </div>

      {busyLabel && (
        <div className="live-activity" role="status" aria-live="polite">
          <span className="live-spinner" aria-hidden="true" />
          <div className="live-activity-body">
            <strong>Working — {busyLabel}</strong>
            <span className="live-activity-msg">
              {liveEvents.length > 0
                ? String(liveEvents[liveEvents.length - 1].message ?? '')
                : 'Backend is running… waiting for the next progress message'}
            </span>
          </div>
          <span className="live-activity-count">
            {liveEvents.length > 0 ? `${liveEvents.length} live log lines` : 'running'}
          </span>
        </div>
      )}

      {runError && (
        <div className="banner warn" role="status">
          <span>Refresh failed — showing last known state ({runError}).</span>
        </div>
      )}

      {/* ---- three-column body ---------------------------------- */}
      <div className="wb-body">
        <LeftRail run={run} />

        <section className="wb-center" aria-label="Pipeline and preview" ref={centerRef}>
          <div className="wb-graph-pane" style={{ height: `${split}%` }}>
            <RunGraph run={run} selectedId={selectedNodeId} onSelect={selectNode} />
          </div>
          <Splitter value={split} onChange={setSplit} />
          <div className="wb-preview-pane">
            <PreviewPanel run={run} />
          </div>
        </section>

        <aside className="wb-inspector-pane" aria-label="Inspector">
          <Inspector run={run} />
        </aside>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* draggable divider between graph and preview                         */
/* ------------------------------------------------------------------ */

interface SplitterProps {
  value: number;
  onChange: (v: number) => void;
}

function Splitter({ value, onChange }: SplitterProps) {
  function startDrag(e: ReactPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    const el = document.querySelector('.wb-center');
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const move = (ev: PointerEvent) => {
      const pct = ((ev.clientY - rect.top) / rect.height) * 100;
      onChange(Math.max(25, Math.min(75, pct)));
    };
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  }

  return (
    <div
      className="wb-split"
      role="separator"
      aria-orientation="horizontal"
      aria-label="Resize graph and preview"
      aria-valuenow={Math.round(value)}
      aria-valuemin={25}
      aria-valuemax={75}
      tabIndex={0}
      onPointerDown={startDrag}
      onKeyDown={(e: ReactKeyboardEvent<HTMLDivElement>) => {
        if (e.key === 'ArrowUp') onChange(Math.max(25, value - 4));
        if (e.key === 'ArrowDown') onChange(Math.min(75, value + 4));
      }}
    />
  );
}
