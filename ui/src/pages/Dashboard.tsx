import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import ActionButton from '../components/ActionButton';
import ArtifactImage from '../components/ArtifactImage';
import EmptyState from '../components/EmptyState';
import FileDrop from '../components/FileDrop';
import StatusBadge from '../components/StatusBadge';
import ViewPicker from '../components/ViewPicker';
import { api } from '../api';
import { useStore, shouldAutoRefresh } from '../store';
import type { Run } from '../types';
import { ALL_VIEW_NAMES, MIN_VIEWS } from '../views';
import {
  canonicalStatus,
  clip,
  fmtCost,
  fmtTime,
  isLiveStatus,
  totalCost,
} from '../util';

const FALLBACK_PROVIDERS = [
  { id: 'opencode', label: 'OpenCode — Nano Banana', available: true },
  { id: 'gemini', label: 'Google Gemini — Nano Banana', available: true },
  { id: 'web_manual', label: 'Gemini web — manual queue (free)', available: true },
  { id: 'demo', label: 'Offline demo', available: true },
];

function runThumb(run: Run): string | undefined {
  const direct =
    (typeof run.thumbnail === 'string' && run.thumbnail) ||
    (typeof run.preview_image === 'string' && run.preview_image) ||
    (typeof run.cover_image === 'string' && run.cover_image);
  if (direct) return direct;
  const views = Array.isArray(run.views) ? run.views : [];
  for (const view of views) {
    const p = view.generated_path ?? view.clay_path;
    if (typeof p === 'string' && p) return p;
  }
  const atlas = run.atlas;
  if (atlas && typeof atlas === 'object' && !Array.isArray(atlas)) {
    const first = Object.values(atlas as Record<string, unknown>)[0];
    if (typeof first === 'string') return first;
  }
  return undefined;
}

function runViewCount(run: Run): number {
  if (Array.isArray(run.views)) return run.views.length;
  if (typeof run.views_count === 'number') return run.views_count;
  return 0;
}

function RunCard({
  run,
  onOpen,
  onDelete,
  deleting,
}: {
  run: Run;
  onOpen: () => void;
  onDelete: () => void;
  deleting: boolean;
}) {
  const thumb = runThumb(run);
  const cost = totalCost(run);
  const live = isLiveStatus(run.status);
  const next = typeof run.next_action === 'string' ? run.next_action : '';

  return (
    <article className={`run-card ${live ? 'is-live' : ''}`}>
      <button type="button" className="run-card-hit" onClick={onOpen} aria-label={`Open run ${run.name ?? run.id}`} />
      <div className="run-thumb">
        {thumb ? (
          <ArtifactImage runId={run.id} path={thumb} alt="" fallbackText="no preview" />
        ) : (
          <div className="run-thumb-ph" aria-hidden="true">◆</div>
        )}
        <div className="run-thumb-status">
          <StatusBadge status={run.status} />
        </div>
      </div>

      <div className="run-card-body">
        <div className="run-card-title">
          <h3>{run.name || 'Untitled run'}</h3>
          <span className="run-provider" title={`Provider: ${run.provider ?? 'unknown'}`}>
            {run.provider ?? '—'}
          </span>
        </div>

        <dl className="run-card-facts">
          <div>
            <dt>Views</dt>
            <dd>{runViewCount(run)}</dd>
          </div>
          <div>
            <dt>Created</dt>
            <dd>{fmtTime(run.created_at ?? run.updated_at)}</dd>
          </div>
          <div>
            <dt>Budget</dt>
            <dd title="Sum of per-node paid costs">{cost != null ? fmtCost(cost) : '—'}</dd>
          </div>
        </dl>

        {next && (
          <p className="run-next" title={next}>
            <span className="run-next-label">next</span> {clip(next, 90)}
          </p>
        )}
        {!next && run.status && canonicalStatus(run.status) === 'done' && (
          <p className="run-next done">
            <span className="run-next-label">done</span> run complete
          </p>
        )}
      </div>

      <div className="run-card-foot">
        <span className={`run-live ${live ? 'on' : ''}`}>
          {live ? 'refreshing…' : 'idle'}
        </span>
        <span className="run-open">Open workbench →</span>
        <button
          type="button"
          className="run-delete"
          disabled={deleting}
          title={
            live
              ? 'Wait for the running action to finish before deleting this run'
              : 'Delete this run and all its files from the workspace (asks for confirmation)'
          }
          onClick={(e) => {
            e.stopPropagation();
            onDelete();
          }}
        >
          {deleting ? 'Deleting…' : 'Delete'}
        </button>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* New Run dialog                                                      */
/* ------------------------------------------------------------------ */

interface NewRunProps {
  open: boolean;
  onClose: () => void;
}

function NewRunDialog({ open, onClose }: NewRunProps) {
  const navigate = useNavigate();
  const pushToast = useStore((s) => s.pushToast);
  const loadRuns = useStore((s) => s.loadRuns);
  const catalog = useStore((s) => s.providerCatalog);
  const providerOptions = catalog.length > 0 ? catalog : FALLBACK_PROVIDERS;

  const [name, setName] = useState('');
  const [meshFiles, setMeshFiles] = useState<File[]>([]);
  const [refFiles, setRefFiles] = useState<File[]>([]);
  const [direction, setDirection] = useState('');
  const [provider, setProvider] = useState<string>('opencode');
  const [pbrProvider, setPbrProvider] = useState<string>('derived');
  const [selectedViews, setSelectedViews] = useState<string[]>([...ALL_VIEW_NAMES]);
  const [autoApprove, setAutoApprove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (meshFiles.length === 0) {
      setError('A mesh file (.obj / .fbx / .glb / .gltf / .stl / .usd) is required.');
      return;
    }
    if (selectedViews.length < MIN_VIEWS) {
      setError(`Select at least ${MIN_VIEWS} views to generate.`);
      return;
    }
    setBusy(true);
    try {
      const uploaded = await api.upload([...meshFiles, ...refFiles]);
      if (!uploaded.mesh) {
        throw new Error('Upload succeeded but returned no file paths.');
      }
      const run = await api.createRun({
        name: name.trim() || meshFiles[0].name.replace(/\.[^.]+$/, ''),
        mesh_path: uploaded.mesh,
        reference_paths: uploaded.refs,
        provider,
        pbr_provider: pbrProvider,
        view_names: selectedViews,
        art_direction: direction,
        auto_approve: autoApprove,
      });
      pushToast('success', 'Run created.');
      await loadRuns();
      const id = run && typeof run.id === 'string' ? run.id : null;
      onClose();
      if (id) navigate(`/run/${id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="new-run-title"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <h2 id="new-run-title">New texturing run</h2>
          <button type="button" className="icon-btn" aria-label="Close dialog" onClick={onClose}>
            ×
          </button>
        </div>

        <form className="modal-body" onSubmit={submit}>
          <div className="field">
            <label className="field-label" htmlFor="nr-name">Run name</label>
            <input
              id="nr-name"
              className="input"
              value={name}
              placeholder="e.g. Rusty robot — hero asset"
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          <FileDrop
            label="Mesh file"
            hint=".obj, .fbx, .glb/.gltf, .stl, .usd/.usda/.usdc/.usdz — required (no Blender needed)"
            accept=".obj,.fbx,.glb,.gltf,.stl,.ply,.usd,.usda,.usdc,.usdz"
            files={meshFiles}
            onFiles={setMeshFiles}
            disabled={busy}
          />

          <FileDrop
            label="Reference images"
            hint="Optional — the look you want to hit"
            accept="image/*"
            multiple
            files={refFiles}
            onFiles={setRefFiles}
            disabled={busy}
          />

          <div className="field">
            <label className="field-label" htmlFor="nr-direction">Art direction</label>
            <textarea
              id="nr-direction"
              className="textarea"
              rows={4}
              value={direction}
              placeholder="Weathered painted metal, chipped edges, matte finish, warm workshop light…"
              onChange={(e) => setDirection(e.target.value)}
            />
            <span className="field-hint">Becomes the brief every stage reads from.</span>
          </div>

          <div className="field">
            <span className="field-label" id="nr-views-label">Views to generate</span>
            <ViewPicker value={selectedViews} onChange={setSelectedViews} disabled={busy} />
            <span className="field-hint">
              Estimated paid calls for views:{' '}
              <strong>
                {1 + selectedViews.length}
                {pbrProvider === 'image' && provider !== 'demo' ? ` + ${selectedViews.length} PBR` : ''}
                {pbrProvider === 'fal' && provider !== 'demo' ? ` + ${selectedViews.length} PBR` : ''}
              </strong>{' '}
              (1 look sheet + {selectedViews.length} view images
              {pbrProvider === 'image' && provider !== 'demo' ? '; PBR maps reuse the image provider, 1 sheet per view' : ''}
              {pbrProvider === 'fal' && provider !== 'demo' ? '; fal PATINA bills per view and per map' : ''}
              ). Fewer views = lower cost.
            </span>
          </div>

          <div className="field-row">
            <div className="field">
              <label className="field-label" htmlFor="nr-provider">Provider</label>
              <select
                id="nr-provider"
                className="input"
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
              >
                {providerOptions.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                    {p.available === false ? '  (not configured)' : ''}
                  </option>
                ))}
              </select>
              {(() => {
                const info = providerOptions.find((p) => p.id === provider);
                const note = info && 'privacy_note' in info ? String(info.privacy_note ?? '') : '';
                return note ? <span className="field-hint">{note}</span> : null;
              })()}
            </div>

            <div className="field">
              <label className="field-label" htmlFor="nr-pbr-provider">PBR provider</label>
              <select
                id="nr-pbr-provider"
                className="input"
                value={pbrProvider}
                onChange={(e) => setPbrProvider(e.target.value)}
              >
                <option value="derived">derived - deterministic fallback (free, always available)</option>
                <option value="image">image - same API provider as views (AI PBR map sheet, 1 paid call/view)</option>
                <option value="fal">fal PATINA - hosted PBR (requires FAL_KEY)</option>
              </select>
            </div>

            <label className="checkbox">
              <input
                type="checkbox"
                checked={autoApprove}
                onChange={(e) => setAutoApprove(e.target.checked)}
              />
              <span>Auto-approve review steps</span>
            </label>
          </div>

          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}

          <div className="modal-foot">
            <ActionButton variant="ghost" onClick={onClose} disabled={busy}>
              Cancel
            </ActionButton>
            <ActionButton variant="primary" type="submit" busy={busy}>
              Create run
            </ActionButton>
          </div>
        </form>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Dashboard                                                           */
/* ------------------------------------------------------------------ */

export default function Dashboard() {
  const runs = useStore((s) => s.runs);
  const runsLoading = useStore((s) => s.runsLoading);
  const runsError = useStore((s) => s.runsError);
  const loadRuns = useStore((s) => s.loadRuns);
  const pushToast = useStore((s) => s.pushToast);
  const navigate = useNavigate();

  const [dialogOpen, setDialogOpen] = useState(false);
  const [demoBusy, setDemoBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  async function deleteRun(run: Run) {
    const label = run.name || run.id;
    if (!window.confirm(`Delete run “${label}” permanently?\n\nThis removes its entire folder from the workspace (inputs, images, PBR maps, bakes, package and share).`)) {
      return;
    }
    setDeletingId(run.id);
    try {
      await api.deleteRun(run.id);
      if (useStore.getState().run?.id === run.id) useStore.getState().clearRun();
      pushToast('success', `Run “${label}” deleted.`);
      await loadRuns();
    } catch (err) {
      pushToast('error', `Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setDeletingId(null);
    }
  }

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  // Auto-refresh the list while anything is moving.
  useEffect(() => {
    const live = runs.some((r) => shouldAutoRefresh(r));
    if (!live) return;
    const t = window.setInterval(() => void loadRuns(), 5000);
    return () => window.clearInterval(t);
  }, [runs, loadRuns]);

  const sorted = useMemo(() => {
    return [...runs].sort((a, b) => {
      const ta = String(a.updated_at ?? a.created_at ?? '');
      const tb = String(b.updated_at ?? b.created_at ?? '');
      return tb.localeCompare(ta);
    });
  }, [runs]);

  async function launchDemo() {
    setDemoBusy(true);
    try {
      const run = await api.createRun({
        demo: true,
        demo_sample: 'spaceship',
        name: 'Spaceship demo',
        provider: 'demo',
        auto_approve: true,
      });
      pushToast('success', 'Offline demo launched — no paid calls.');
      await loadRuns();
      const id = run && typeof run.id === 'string' ? run.id : null;
      if (id) navigate(`/run/${id}`);
    } catch (err) {
      pushToast(
        'error',
        `Demo launch failed: ${err instanceof Error ? err.message : String(err)}`,
      );
    } finally {
      setDemoBusy(false);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Runs</h1>
          <p className="page-sub">
            {runs.length} run{runs.length === 1 ? '' : 's'} · local workbench for the
            cloud-assisted texturing pipeline
          </p>
        </div>
        <div className="page-actions">
          <ActionButton
            variant="secondary"
            icon="⟳"
            onClick={() => void loadRuns()}
            busy={runsLoading && runs.length === 0}
          >
            Refresh
          </ActionButton>
          <ActionButton variant="success" icon="▶" busy={demoBusy} onClick={launchDemo}>
            Offline demo
          </ActionButton>
          <ActionButton variant="primary" icon="＋" onClick={() => setDialogOpen(true)}>
            New run
          </ActionButton>
        </div>
      </div>


      {runsError && (
        <div className="banner error" role="alert">
          <span>Could not load runs: {runsError}</span>
          <ActionButton size="sm" onClick={() => void loadRuns()}>
            Retry
          </ActionButton>
        </div>
      )}

      {runsLoading && runs.length === 0 && (
        <div className="card-grid" aria-busy="true" aria-label="Loading runs">
          {[0, 1, 2].map((i) => (
            <div key={i} className="run-card skeleton">
              <div className="sk sk-thumb" />
              <div className="sk sk-line" />
              <div className="sk sk-line short" />
            </div>
          ))}
        </div>
      )}

      {!runsLoading && !runsError && sorted.length === 0 && (
        <EmptyState
          icon="▤"
          title="No runs yet"
          hint="Upload a mesh to start a texturing run, or launch the offline demo to see the whole pipeline at work."
          action={
            <div className="empty-actions">
              <ActionButton variant="success" busy={demoBusy} onClick={launchDemo}>
                Offline demo
              </ActionButton>
              <ActionButton variant="primary" onClick={() => setDialogOpen(true)}>
                New run
              </ActionButton>
            </div>
          }
        />
      )}

      {sorted.length > 0 && (
        <div className="card-grid">
          {sorted.map((run) => (
            <RunCard
              key={run.id}
              run={run}
              deleting={deletingId === run.id}
              onDelete={() => void deleteRun(run)}
              onOpen={() => navigate(`/run/${run.id}`)}
            />
          ))}
        </div>
      )}

      <NewRunDialog
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
      />
    </div>
  );
}
