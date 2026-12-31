import { useCallback, useEffect, useMemo, useState } from 'react';
import ActionButton from '../components/ActionButton';
import ArtifactImage from '../components/ArtifactImage';
import EmptyState from '../components/EmptyState';
import StatusBadge from '../components/StatusBadge';
import { api } from '../api';
import { useStore } from '../store';
import type { Run, RunView } from '../types';
import { canonicalStatus, clip, copyText, fmtTime } from '../util';

const GEMINI_STEPS = [
  'Open gemini.google.com in a normal browser tab — no API key, no extension.',
  'Paste the prompt for this view verbatim.',
  'Attach the references below in the numbered order shown (1 → N).',
  'Generate, then pick the frame that best matches the clay reference.',
  'Download the result as PNG and name it after the view id.',
];

const INBOX_STEPS = [
  'Drop the downloaded PNG into this run’s inbox folder on disk (the backend watches it).',
  'Keep the original file name — the importer matches on the view id.',
  'Press Import below; already-imported files are skipped.',
];

function isPendingView(view: RunView): boolean {
  const status = canonicalStatus(view.status);
  return status !== 'done' && status !== 'accepted' && status !== 'approved';
}

function ViewQueueCard({
  run,
  view,
  index,
  onImported,
}: {
  run: Run;
  view: RunView;
  index: number;
  onImported: () => void;
}) {
  const runAction = useStore((s) => s.runAction);
  const pushToast = useStore((s) => s.pushToast);
  const [busy, setBusy] = useState<'copy' | 'import' | null>(null);

  const references = view.references ?? run.references ?? [];

  async function copyPrompt() {
    setBusy('copy');
    try {
      const ok = await copyText(view.prompt ?? '');
      pushToast(
        ok ? 'success' : 'error',
        ok ? `Prompt for ${view.name ?? view.id} copied.` : 'Could not copy the prompt.',
      );
    } finally {
      setBusy(null);
    }
  }

  async function doImport() {
    setBusy('import');
    try {
      const importView = view.import_id !== undefined ? view.import_id : view.id;
      const ok = await runAction(
        run.id,
        { action: 'import_web', ...(importView ? { view: importView } : {}) },
        { successMessage: `Import requested for ${view.name ?? view.id}.` },
      );
      if (ok) onImported();
    } finally {
      setBusy(null);
    }
  }

  return (
    <article className="queue-card" aria-label={`Web queue card for ${view.name ?? view.id}`}>
      <header className="queue-head">
        <div>
          <span className="queue-index">#{index + 1}</span>
          <h3>{view.name || view.id}</h3>
        </div>
        <div className="queue-head-right">
          <span className="no-paid" title="This workflow runs in your browser only">
            no paid call
          </span>
          <StatusBadge status={view.status} />
        </div>
      </header>

      <div className="queue-body">
        <div className="queue-col">
          <span className="port-label">prompt</span>
          <p className="queue-prompt">{view.prompt || 'No prompt stored for this view yet.'}</p>
          <div className="queue-actions">
            <ActionButton
              size="sm"
              variant="primary"
              icon="⧉"
              busy={busy === 'copy'}
              disabled={!view.prompt}
              onClick={() => void copyPrompt()}
            >
              Copy prompt
            </ActionButton>
          </div>

          <span className="port-label">references — attach in this order</span>
          <ol className="queue-refs">
            {references.length === 0 && (
              <li className="muted">No reference images uploaded for this run.</li>
            )}
            {references.map((ref, i) => (
              <li key={`${ref}-${i}`}>
                <span className="queue-ref-num" aria-hidden="true">{i + 1}</span>
                <ArtifactImage
                  runId={run.id}
                  path={ref}
                  alt={`Reference ${i + 1}`}
                  fallbackText="?"
                />
                <span className="queue-ref-name" title={ref}>
                  {ref.split(/[\\/]/).pop()}
                </span>
              </li>
            ))}
          </ol>
        </div>

        <div className="queue-col">
          <span className="port-label">gemini web instructions</span>
          <ol className="queue-steps">
            {GEMINI_STEPS.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>

          <span className="port-label">download & inbox</span>
          <ol className="queue-steps">
            {INBOX_STEPS.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>

          <div className="queue-actions">
            <ActionButton
              size="sm"
              variant="success"
              busy={busy === 'import'}
              onClick={() => void doImport()}
            >
              ⇩ Import from inbox
            </ActionButton>
            <span className="queue-hint">Import runs locally — no provider is billed.</span>
          </div>
        </div>
      </div>
    </article>
  );
}

export default function WebQueue() {
  const runs = useStore((s) => s.runs);
  const loadRuns = useStore((s) => s.loadRuns);
  const activeRun = useStore((s) => s.run);
  const runAction = useStore((s) => s.runAction);
  const pushToast = useStore((s) => s.pushToast);

  const [runId, setRunId] = useState<string>('');
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [jobs, setJobs] = useState<unknown[]>([]);
  const [jobsBusy, setJobsBusy] = useState(false);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    if (!runId && runs.length > 0) {
      setRunId(activeRun?.id ?? runs[0].id);
    }
  }, [runs, runId, activeRun]);

  const fetchRun = useCallback(async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      const r = await api.run(id);
      setRun(r);
      const j = await api.webJobs(id).catch(() => null);
      if (Array.isArray(j)) setJobs(j);
      else if (j && typeof j === 'object') {
        const rec = j as Record<string, unknown>;
        setJobs(Array.isArray(rec.jobs) ? rec.jobs : []);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (runId) void fetchRun(runId);
  }, [runId, fetchRun]);

  const pendingViews = useMemo(
    () => (run?.views ?? []).filter(isPendingView),
    [run],
  );

  const jobViews = useMemo<RunView[]>(() => {
    return jobs.map((job, i) => {
      const rec = (job ?? {}) as Record<string, unknown>;
      const isStyle = rec.kind === 'style_sheet';
      return {
        id: String(rec.job_id ?? rec.view ?? `job-${i}`),
        import_id: typeof rec.view === 'string' ? rec.view : undefined,
        name: isStyle ? 'Style sheet' : String(rec.view ?? rec.name ?? `Job ${i + 1}`),
        status: String(rec.status ?? 'pending'),
        prompt: String(rec.prompt_preview ?? rec.prompt ?? ''),
        references: Array.isArray(rec.references) ? (rec.references as string[]) : [],
      } satisfies RunView;
    });
  }, [jobs]);

  const cards = jobViews.length > 0 ? jobViews : pendingViews;

  async function refreshJobs() {
    if (!run) return;
    setJobsBusy(true);
    try {
      await runAction(run.id, { action: 'web_jobs' }, { successMessage: 'Web jobs refreshed.' });
      const j = await api.webJobs(run.id).catch(() => null);
      if (Array.isArray(j)) setJobs(j);
      else if (j && typeof j === 'object') {
        const rec = j as Record<string, unknown>;
        setJobs(Array.isArray(rec.jobs) ? rec.jobs : []);
      }
    } finally {
      setJobsBusy(false);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Manual Web Queue</h1>
          <p className="page-sub">
            Drive the web provider by hand: copy prompts, attach references, download results
            and import them. Nothing here triggers a paid API call.
          </p>
        </div>
        <div className="page-actions">
          <label className="field-inline" htmlFor="queue-run">
            <span>run</span>
            <select
              id="queue-run"
              className="input input-sm"
              value={runId}
              onChange={(e) => setRunId(e.target.value)}
            >
              {runs.length === 0 && <option value="">no runs</option>}
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name || r.id}
                </option>
              ))}
            </select>
          </label>
          <ActionButton
            busy={loading}
            icon="⟳"
            onClick={() => runId && void fetchRun(runId)}
          >
            Refresh
          </ActionButton>
          <ActionButton
            variant="secondary"
            busy={jobsBusy}
            icon="↻"
            onClick={() => void refreshJobs()}
          >
            Refresh web jobs
          </ActionButton>
        </div>
      </div>

      <div className="banner info">
        <span className="no-paid" title="No provider is billed from this page">
          no paid call
        </span>
        <span>
          <strong>Manual mode:</strong> prompts are copied to your clipboard and files are
          imported from the local inbox. The browser never calls a provider directly.
        </span>
      </div>

      {error && (
        <div className="banner error" role="alert">
          <span>{error}</span>
          <ActionButton size="sm" onClick={() => runId && void fetchRun(runId)}>
            Retry
          </ActionButton>
        </div>
      )}

      {!run && loading && <p className="muted" aria-busy="true">Loading run…</p>}

      {run && (
        <>
          {cards.length === 0 ? (
            <EmptyState
              icon="✓"
              title="Queue is clear"
              hint="Every view for this run has been handled — or the sequential views stage has not produced any yet."
            />
          ) : (
            <div className="queue-list">
              {cards.map((view, i) => (
                <ViewQueueCard
                  key={view.id}
                  run={run}
                  view={view}
                  index={i}
                  onImported={() => void fetchRun(run.id)}
                />
              ))}
            </div>
          )}

          <section className="panel jobs-panel" aria-label="Web jobs">
            <div className="panel-head">
              <h2>Backend web jobs</h2>
              <span className="muted">
                {jobs.length} job{jobs.length === 1 ? '' : 's'} · updated {fmtTime(run.updated_at)}
              </span>
            </div>
            {jobs.length === 0 ? (
              <p className="muted">
                No jobs reported. Press <em>Refresh web jobs</em> to ask the backend
                (<code>POST /action {'{action: "web_jobs"}'}</code>).
              </p>
            ) : (
              <ul className="job-list">
                {jobs.map((job, i) => {
                  const rec = (job ?? {}) as Record<string, unknown>;
                  const label =
                    (typeof rec.view === 'string' && rec.view) ||
                    (typeof rec.id === 'string' && rec.id) ||
                    `job ${i + 1}`;
                  const status = rec.status ?? rec.state ?? 'pending';
                  const detail =
                    (typeof rec.message === 'string' && rec.message) ||
                    (typeof rec.file === 'string' && `file: ${rec.file}`) ||
                    '';
                  return (
                    <li key={i} className="job-item">
                      <StatusBadge status={status} />
                      <strong>{label}</strong>
                      <span className="muted">{clip(detail, 90)}</span>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
