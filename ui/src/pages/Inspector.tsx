import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api';
import ActionButton from '../components/ActionButton';
import ArtifactImage from '../components/ArtifactImage';
import EmptyState from '../components/EmptyState';
import StatusBadge from '../components/StatusBadge';
import ViewPicker from '../components/ViewPicker';
import { ALL_VIEW_NAMES, MIN_VIEWS } from '../views';
import { PIPELINE, downstreamOf, nodeInfo } from '../graph/topology';
import { useStore } from '../store';
import type { Run, RunNode, RunView } from '../types';
import {
  clip,
  copyText,
  fmtCost,
  fmtPercent,
  fmtTime,
  nextStepLabel,
  nodeLabel,
  normalizeArtifacts,
  normalizeSockets,
} from '../util';

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

function useBusy(): [Record<string, boolean>, (key: string, fn: () => Promise<unknown>) => Promise<void>] {
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const run = useCallback(async (key: string, fn: () => Promise<unknown>) => {
    setBusy((b) => ({ ...b, [key]: true }));
    try {
      await fn();
    } finally {
      setBusy((b) => ({ ...b, [key]: false }));
    }
  }, []);
  return [busy, run];
}

function noteKey(runId: string, viewId: string): string {
  return `ft.note.${runId}.${viewId}`;
}

function loadNote(runId: string, viewId: string): string {
  try {
    return window.localStorage.getItem(noteKey(runId, viewId)) ?? '';
  } catch {
    return '';
  }
}

function saveNote(runId: string, viewId: string, value: string): void {
  try {
    window.localStorage.setItem(noteKey(runId, viewId), value);
  } catch {
    /* storage unavailable — note simply stays in memory */
  }
}

function Section({
  title,
  children,
  actions,
  id,
}: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
  id?: string;
}) {
  return (
    <section className="insp-section" aria-label={title}>
      <div className="insp-head">
        <h3 id={id}>{title}</h3>
        {actions && <div className="insp-head-actions">{actions}</div>}
      </div>
      <div className="insp-body">{children}</div>
    </section>
  );
}

function ParamsTable({ params }: { params: Record<string, unknown> }) {
  const entries = Object.entries(params ?? {});
  if (entries.length === 0) return <p className="muted">No parameters.</p>;
  return (
    <dl className="kv">
      {entries.map(([k, v]) => (
        <div key={k} className="kv-row">
          <dt>{k}</dt>
          <dd title={typeof v === 'object' ? JSON.stringify(v) : String(v)}>
            {typeof v === 'object' ? JSON.stringify(v) : String(v)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/* ------------------------------------------------------------------ */
/* view card                                                           */
/* ------------------------------------------------------------------ */

function ViewCard({
  run,
  view,
  selected,
  onSelect,
}: {
  run: Run;
  view: RunView;
  selected: boolean;
  onSelect: () => void;
}) {
  const runAction = useStore((s) => s.runAction);
  const actionBusy = useStore((s) => s.actionBusy);
  const [busy, withBusy] = useBusy();
  const [note, setNote] = useState(() => loadNote(run.id, view.id));

  useEffect(() => {
    setNote(loadNote(run.id, view.id));
  }, [run.id, view.id]);

  const locked = view.locked === true;
  const status = view.status ?? 'pending';
  const reg =
    view.registration && typeof view.registration === 'object'
      ? (view.registration as Record<string, unknown>)
      : null;
  const regDecision =
    reg && typeof reg.decision === 'string'
      ? reg.decision
      : typeof view.registration === 'string'
        ? view.registration
        : null;
  const regIou = reg && typeof reg.iou === 'number' ? reg.iou : null;
  const regReason = reg && typeof reg.reason === 'string' ? reg.reason : '';
  const regConfidence =
    reg && typeof reg.confidence === 'number'
      ? reg.confidence
      : typeof view.confidence === 'number'
        ? view.confidence
        : null;
  const regOverlay = reg && typeof reg.overlay === 'string' ? reg.overlay : null;

  function setNoteValue(value: string) {
    setNote(value);
    saveNote(run.id, view.id, value);
  }

  const act = (key: string, body: Record<string, unknown>, msg: string) =>
    withBusy(key, async () => {
      await runAction(run.id, { ...body, view: view.id, note: note || undefined }, {
        successMessage: msg,
      });
    });

  return (
    <article
      className={`view-card is-${status} ${selected ? 'is-selected' : ''} ${locked ? 'is-locked' : ''}`}
      aria-label={`View ${view.name ?? view.id} — ${status}`}
    >
      <header className="view-head" onClick={onSelect}>
        <strong>{view.name || view.id}</strong>
        <StatusBadge status={status} />
        {locked && (
          <span className="view-lock" title="Locked">
            🔒 locked
          </span>
        )}
      </header>

      <div className="view-shots">
        <figure>
          <ArtifactImage
            runId={run.id}
            path={view.clay_path}
            alt={`Clay reference for ${view.name ?? view.id}`}
            fallbackText="no clay"
          />
          <figcaption>clay</figcaption>
        </figure>
        <figure>
          <ArtifactImage
            runId={run.id}
            path={view.generated_path}
            alt={`Generated view ${view.name ?? view.id}`}
            fallbackText="not generated"
          />
          <figcaption>generated</figcaption>
        </figure>
      </div>

      <dl
        className="view-facts"
        title="Registration compares the generated image's silhouette with the clay guide mask. IoU is their overlap (1 = identical shape). accept = usable, needs_review = borderline, reject = too far off to bake."
      >
        <div>
          <dt>registration</dt>
          <dd>
            {regDecision ?? '—'}
            {regIou != null && <span className="muted"> · IoU {regIou.toFixed(3)}</span>}
          </dd>
        </div>
        <div>
          <dt>confidence</dt>
          <dd>{fmtPercent(regConfidence) ?? '—'}</dd>
        </div>
      </dl>

      {regReason && <p className="view-reg-note">↳ {regReason}</p>}

      {regOverlay && (
        <figure className="view-overlay" title="Registration overlay: compares the generated silhouette with the clay guide mask.">
          <ArtifactImage
            runId={run.id}
            path={regOverlay}
            alt={`Registration overlay for ${view.name ?? view.id}`}
            fallbackText="no overlay"
          />
          <figcaption>registration overlay</figcaption>
        </figure>
      )}

      {view.prompt && (
        <p className="view-prompt" title={view.prompt}>
          {clip(view.prompt, 160)}
        </p>
      )}

      <label className="visually-hidden" htmlFor={`note-${view.id}`}>
        Note for view {view.name ?? view.id}
      </label>
      <textarea
        id={`note-${view.id}`}
        className="textarea textarea-sm"
        rows={2}
        placeholder="Note sent with actions on this view…"
        value={note}
        onChange={(e) => setNoteValue(e.target.value)}
      />

      <div className="view-actions">
        <ActionButton
          size="sm"
          variant="success"
          busy={busy.accept}
          disabled={locked || Boolean(actionBusy)}
          title="Include this view in PBR and the final baked texture."
          onClick={() => act('accept', { action: 'accept_view' }, 'View accepted.')}
        >
          Accept
        </ActionButton>
        <ActionButton
          size="sm"
          variant="danger"
          busy={busy.reject}
          disabled={locked || Boolean(actionBusy)}
          title="Exclude this view from PBR and baking (keep the file, just don't use it)."
          onClick={() => act('reject', { action: 'reject_view' }, 'View rejected.')}
        >
          Reject
        </ActionButton>
        <ActionButton
          size="sm"
          busy={busy.lock}
          disabled={Boolean(actionBusy)}
          title="Lock protects this view from being overwritten by Retry."
          onClick={() =>
            act('lock', { action: 'lock', locked: !locked }, locked ? 'View unlocked.' : 'View locked.')
          }
        >
          {locked ? 'Unlock' : 'Lock'}
        </ActionButton>
        <ActionButton
          size="sm"
          busy={busy.retry}
          disabled={Boolean(actionBusy)}
          title="Regenerate only this view now (one paid image call). Progress streams in the activity bar; its PBR and the bake become stale."
          onClick={() =>
            act('retry', { action: 'retry' }, `View ${view.name ?? view.id} regenerated.`)
          }
        >
          Retry
        </ActionButton>
        <ActionButton
          size="sm"
          variant="ghost"
          icon="⧉"
          onClick={async () => {
            const ok = await copyText(view.prompt ?? '');
            useStore.getState().pushToast(
              ok ? 'success' : 'error',
              ok ? 'Prompt copied.' : 'Could not copy prompt.',
            );
          }}
        >
          Copy prompt
        </ActionButton>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* Intake: replace mesh                                                */
/* ------------------------------------------------------------------ */

function MeshReplacePanel({ run }: { run: Run }) {
  const loadRun = useStore((s) => s.loadRun);
  const pushToast = useStore((s) => s.pushToast);
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const asset = (run as unknown as { asset?: { mesh_path?: string; name?: string } }).asset;
  const meshPath = asset?.mesh_path ?? String(run.mesh_path ?? '—');

  async function onFile(file: File | undefined) {
    if (!file) return;
    if (!window.confirm(
      `Replace the current mesh with “${file.name}”?\n\nAll downstream outputs (geometry, generated views, PBR maps, bakes, package, share) will be cleared and the run restarts at Intake.`,
    )) return;
    setBusy(true);
    try {
      await api.replaceMesh(run.id, file);
      pushToast('success', 'Mesh replaced — downstream stages cleared; press Next to rebuild geometry.');
      await loadRun(run.id);
      await useStore.getState().loadRuns();
    } catch (err) {
      pushToast('error', `Mesh replace failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  }

  return (
    <div className="mesh-replace">
      <dl className="kv">
        <div className="kv-row"><dt>current mesh</dt><dd className="mono">{meshPath}</dd></div>
      </dl>
      <input
        ref={inputRef}
        type="file"
        accept=".obj,.fbx,.glb,.gltf,.stl,.ply,.usd,.usda,.usdc,.usdz"
        style={{ display: 'none' }}
        onChange={(e) => void onFile(e.target.files?.[0])}
      />
      <div className="view-actions">
        <ActionButton
          size="sm"
          variant="primary"
          busy={busy}
          onClick={() => inputRef.current?.click()}
        >
          ⤓ Replace mesh…
        </ActionButton>
      </div>
      <p className="insp-help">
        Accepts .obj, .fbx, .glb/.gltf, .stl, .ply and .usd/.usda/.usdc/.usdz — all load
        natively without Blender (STL without UVs gets an automatic xatlas UV atlas).
        Replacing clears geometry, view packets, generated views, PBR maps, bakes,
        package and share so nothing from the old mesh reaches the new result.
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* View selection (which cameras to generate)                          */
/* ------------------------------------------------------------------ */

function currentViewSelection(run: Run): string[] {
  const fromSettings = run.settings?.view_names;
  if (Array.isArray(fromSettings) && fromSettings.length > 0) {
    return ALL_VIEW_NAMES.filter((n) => fromSettings.includes(n));
  }
  const fromViews = (run.views ?? [])
    .map((v) => String(v.name ?? v.id ?? ''))
    .filter((n) => ALL_VIEW_NAMES.includes(n));
  if (fromViews.length > 0) return ALL_VIEW_NAMES.filter((n) => fromViews.includes(n));
  return [...ALL_VIEW_NAMES];
}

function ViewSelectionPanel({ run }: { run: Run }) {
  const saveSettings = useStore((s) => s.saveSettings);
  const actionBusy = useStore((s) => s.actionBusy);
  const current = useMemo(() => currentViewSelection(run), [run]);
  const [selected, setSelected] = useState<string[]>(current);
  const [saving, setSaving] = useState(false);
  const syncKey = `${run.id}:${current.join(',')}`;
  useEffect(() => {
    setSelected(current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncKey]);
  const dirty = selected.join(',') !== current.join(',');
  const stage = String(run.status ?? '').toLowerCase();
  const prepared =
    (stage !== 'intake' && stage !== 'prepare') ||
    (run.views ?? []).some((v) => Boolean(v.clay_path) || Boolean(v.generated_path));

  async function save() {
    if (selected.length < MIN_VIEWS) {
      useStore.getState().pushToast('info', `Select at least ${MIN_VIEWS} views.`);
      return;
    }
    if (prepared) {
      if (
        !window.confirm(
          `Change the view selection to ${selected.length} views (${selected.join(', ')})?\n\n` +
            'This clears geometry, generated views, PBR maps, bakes, package and share and restarts the run at Intake.\n\n' +
            'Already paid image calls cannot be refunded.',
        )
      ) {
        return;
      }
    }
    setSaving(true);
    try {
      await saveSettings(run.id, { view_names: selected });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="view-selection-panel">
      <span className="field-label">Views to generate</span>
      <ViewPicker value={selected} onChange={setSelected} disabled={saving || Boolean(actionBusy)} />
      <div className="view-actions">
        <ActionButton
          size="sm"
          variant="primary"
          busy={saving}
          disabled={!dirty || Boolean(actionBusy)}
          title={
            prepared
              ? 'Changing views after geometry prep clears geometry, generated views, PBR, bakes, package and share and returns to Intake.'
              : 'Save the view selection; it is used when geometry is prepared.'
          }
          onClick={() => void save()}
        >
          Save view selection
        </ActionButton>
        {dirty && <span className="muted">unsaved changes</span>}
      </div>
      <p className="insp-help">
        {prepared
          ? 'Changing views after geometry prep clears geometry, generated views, PBR maps, bakes, package and share and restarts at Intake.'
          : 'Pick only the cameras you need: each view image is one paid call (plus the single look sheet). Recommended minimum is 6 axis views; 4 diagonal views are optional extra coverage.'}
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* PBR provider + map toggles                                          */
/* ------------------------------------------------------------------ */

const PBR_MAP_OPTIONS: Array<[string, string]> = [
  ['roughness', 'Roughness'],
  ['metallic', 'Metallic'],
  ['normal', 'Normal'],
  ['ao', 'Ambient occlusion'],
  ['height', 'Height'],
];

function PbrSettingsPanel({ run }: { run: Run }) {
  const saveSettings = useStore((s) => s.saveSettings);
  const actionBusy = useStore((s) => s.actionBusy);
  const rawMaps = (run as unknown as { settings?: { pbr_maps?: string[] } }).settings?.pbr_maps;
  const mapsNow = useMemo(
    () => (Array.isArray(rawMaps) && rawMaps.length ? rawMaps : ['roughness', 'metallic', 'normal', 'ao']),
    [rawMaps],
  );
  const providerNow = String(run.pbr_provider ?? 'derived');
  const [provider, setProvider] = useState(providerNow);
  const [maps, setMaps] = useState<string[]>(mapsNow);
  const [saving, setSaving] = useState(false);
  const syncKey = `${run.id}:${providerNow}:${mapsNow.join(',')}`;
  useEffect(() => {
    setProvider(providerNow);
    setMaps(mapsNow);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncKey]);
  const dirty = provider !== providerNow || maps.join(',') !== mapsNow.join(',');

  const toggleMap = (m: string) =>
    setMaps((cur) => (cur.includes(m) ? cur.filter((x) => x !== m) : [...cur, m]));

  async function save() {
    if (maps.length === 0) {
      useStore.getState().pushToast('info', 'Select at least one PBR map.');
      return;
    }
    setSaving(true);
    try {
      await saveSettings(run.id, { pbr_provider: provider, pbr_maps: maps });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="pbr-settings">
      <div className="field">
        <label className="field-label" htmlFor="pbr-node-provider">PBR provider</label>
        <select
          id="pbr-node-provider"
          className="input"
          value={provider}
          onChange={(e) => setProvider(e.target.value)}
          disabled={saving || Boolean(actionBusy)}
        >
          <option value="derived">derived — free local heuristics (always computes all maps)</option>
          <option value="image">image — same API provider as views (1 paid call / view)</option>
          <option value="fal">fal — hosted PATINA (paid per view, per map)</option>
        </select>
      </div>
      <div className="field">
        <span className="field-label">Maps to generate</span>
        <div className="map-toggles">
          {PBR_MAP_OPTIONS.map(([key, label]) => (
            <label key={key} className="toggle-chip">
              <input
                type="checkbox"
                checked={maps.includes(key)}
                onChange={() => toggleMap(key)}
                disabled={saving || Boolean(actionBusy)}
              />
              <span>{label}</span>
            </label>
          ))}
        </div>
        <span className="field-hint">
          Unselected or unsupported maps fall back to the free deterministic derived maps.
          {provider === 'fal' && ' fal PATINA supports roughness, metallic, normal, height (no AO).'}
          {provider === 'image' && ' image generates one combined sheet per view regardless of how many maps are ticked.'}
          {provider === 'derived' && ' derived always computes every map locally for free.'}
        </span>
      </div>
      <div className="view-actions">
        <ActionButton
          size="sm"
          variant="primary"
          busy={saving}
          disabled={!dirty || Boolean(actionBusy)}
          title="Save PBR provider + selected maps. If PBR packets already exist they are cleared and the run returns to the PBR stage."
          onClick={() => void save()}
        >
          Save PBR settings
        </ActionButton>
        {dirty && <span className="muted">unsaved changes</span>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* PBR acceptance panel                                                */
/* ------------------------------------------------------------------ */

interface PbrChannelView {
  path?: string;
  source?: string;
  provider?: string;
  fallback?: boolean;
}
interface PbrView {
  provider?: string;
  accepted?: boolean;
  fallback_used?: boolean;
  review_note?: string | null;
  channels?: Record<string, PbrChannelView>;
}

function PbrReviewPanel({ run }: { run: Run }) {
  const runAction = useStore((s) => s.runAction);
  const actionBusy = useStore((s) => s.actionBusy);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const views = (run.views ?? []).filter(
    (v) => String(v.status ?? '').toLowerCase() === 'accepted' && Boolean((v as unknown as { pbr?: PbrView }).pbr),
  );
  if (views.length === 0) {
    return <p className="insp-help">No PBR maps yet. Run Next at the PBR stage first.</p>;
  }
  const pending = views.filter(
    (v) => !(v as unknown as { pbr?: PbrView }).pbr?.accepted,
  ).length;

  const act = async (key: string, body: Record<string, unknown>, msg: string) => {
    setBusyKey(key);
    try {
      await runAction(run.id, body, { successMessage: msg });
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div className="pbr-review">
      <div className="pbr-review-head">
        <span className="muted">
          {pending > 0 ? `${pending} view(s) awaiting PBR acceptance` : 'All PBR maps accepted'}
          {' · '}provider: {String(run.pbr_provider ?? '—')}
        </span>
        <ActionButton
          size="sm"
          variant="success"
          busy={busyKey === 'all'}
          disabled={Boolean(actionBusy) || pending === 0}
          title="Accept every pending PBR packet so the bake can run."
          onClick={() => void act('all', { action: 'accept_all_pbr' }, 'All PBR maps accepted.')}
        >
          ✓ Accept all PBR
        </ActionButton>
      </div>
      <div className="pbr-list">
        {views.map((v) => {
          const pbr = (v as unknown as { pbr?: PbrView }).pbr;
          if (!pbr) return null;
          const accepted = pbr.accepted !== false;
          const maps = ['roughness', 'metallic', 'normal', 'ao', 'height']
            .map((m) => ({ m, ch: pbr.channels?.[m] }))
            .filter((x) => x.ch?.path);
          const paid = ['fal', 'image'].includes(String(pbr.provider));
          return (
            <article key={v.id} className={`pbr-card ${accepted ? 'is-accepted' : 'is-pending'}`}>
              <header>
                <strong>{v.name ?? v.id}</strong>
                <StatusBadge status={accepted ? 'accepted' : 'needs_review'} />
                <span className="chip">{pbr.provider ?? '—'}</span>
                {pbr.fallback_used && <span className="chip">fallback</span>}
              </header>
              {pbr.review_note && <p className="pbr-note">{pbr.review_note}</p>}
              <div className="pbr-maps">
                {maps.map(({ m, ch }) => (
                  <figure key={m} title={`${m} — ${ch?.source ?? ''} ${ch?.provider ?? ''}`}>
                    <ArtifactImage
                      runId={run.id}
                      path={ch?.path}
                      alt={`${v.name ?? v.id} ${m} map`}
                      fallbackText="—"
                    />
                    <figcaption>{m}</figcaption>
                  </figure>
                ))}
              </div>
              <div className="view-actions">
                <ActionButton
                  size="sm"
                  variant="success"
                  busy={busyKey === `a-${v.id}`}
                  disabled={Boolean(actionBusy) || accepted}
                  title="Keep these PBR maps for the bake."
                  onClick={() => void act(`a-${v.id}`, { action: 'accept_pbr', view: v.id }, `PBR accepted: ${v.name}.`)}
                >
                  Accept
                </ActionButton>
                <ActionButton
                  size="sm"
                  variant="danger"
                  busy={busyKey === `r-${v.id}`}
                  disabled={Boolean(actionBusy)}
                  title="Reject these cloud PBR maps and replace them with the free deterministic derived maps for this view."
                  onClick={() => void act(`r-${v.id}`, { action: 'reject_pbr', view: v.id }, `PBR rejected → derived: ${v.name}.`)}
                >
                  Reject → derived
                </ActionButton>
                <ActionButton
                  size="sm"
                  busy={busyKey === `t-${v.id}`}
                  disabled={Boolean(actionBusy)}
                  title={paid
                    ? 'Regenerate this view’s PBR maps with the configured provider (one paid call).'
                    : 'Regenerate this view’s derived PBR maps (free).'}
                  onClick={() => void act(`t-${v.id}`, { action: 'retry_pbr', view: v.id }, `PBR retried: ${v.name}.`)}
                >
                  ↻ Retry PBR
                </ActionButton>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* inspector                                                           */
/* ------------------------------------------------------------------ */

interface Props {
  run: Run;
  /** Render inside the floating Parameters panel (no own header chrome). */
  embedded?: boolean;
}

export default function Inspector({ run, embedded = false }: Props) {
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectedViewId = useStore((s) => s.selectedViewId);
  const selectNode = useStore((s) => s.selectNode);
  const selectView = useStore((s) => s.selectView);
  const saveArtDirection = useStore((s) => s.saveArtDirection);
  const saveSettings = useStore((s) => s.saveSettings);
  const runAction = useStore((s) => s.runAction);
  const providerCatalog = useStore((s) => s.providerCatalog);
  const navigate = useNavigate();
  const [busy, withBusy] = useBusy();

  /* ---- art direction ------------------------------------------- */
  const [direction, setDirection] = useState(run.art_direction ?? '');
  useEffect(() => {
    setDirection(run.art_direction ?? '');
  }, [run.art_direction, run.id]);
  const directionDirty = direction !== (run.art_direction ?? '');

  /* ---- settings -------------------------------------------------- */
  const budgetObj =
    run.budget && typeof run.budget === 'object' ? run.budget : null;
  const maxCallsNow = budgetObj?.max_paid_calls != null ? String(budgetObj.max_paid_calls) : '';
  const paidCallsNow = budgetObj?.paid_calls;
  const pbrNow = typeof run.pbr_provider === 'string' ? run.pbr_provider : 'derived';
  const [provider, setProvider] = useState(run.provider ?? 'opencode');
  const [pbrProvider, setPbrProvider] = useState(pbrNow);
  const [seed, setSeed] = useState(run.seed != null ? String(run.seed) : '');
  const [maxCalls, setMaxCalls] = useState(maxCallsNow);
  useEffect(() => {
    setProvider(run.provider ?? 'opencode');
    setPbrProvider(pbrNow);
    setSeed(run.seed != null ? String(run.seed) : '');
    setMaxCalls(maxCallsNow);
  }, [run.provider, run.pbr_provider, pbrNow, run.seed, run.id, maxCallsNow]);
  const settingsDirty =
    provider !== (run.provider ?? 'opencode') ||
    pbrProvider !== pbrNow ||
    seed !== (run.seed != null ? String(run.seed) : '') ||
    maxCalls !== maxCallsNow;
  const providerOptions: Array<{ id: string; label: string; available?: boolean; privacy_note?: string }> =
    providerCatalog.length > 0
      ? providerCatalog
      : [
          { id: 'opencode', label: 'opencode', available: true },
          { id: 'gemini', label: 'gemini', available: true },
          { id: 'web_manual', label: 'web (manual queue)', available: true },
          { id: 'demo', label: 'demo', available: true },
        ];
  const selectedProviderInfo = providerOptions.find((p) => p.id === provider);

  /* ---- selected node -------------------------------------------- */
  const slot = useMemo(
    () => PIPELINE.find((d) => d.id === selectedNodeId) ?? null,
    [selectedNodeId],
  );
  const node: RunNode | undefined = useMemo(() => {
    if (!selectedNodeId) return undefined;
    return (run.nodes ?? []).find(
      (n) => n.id === selectedNodeId || n.label === selectedNodeId,
    );
  }, [run.nodes, selectedNodeId]);

  const staleTargets = useMemo(() => {
    if (!slot) return [];
    const downstream = downstreamOf(slot.id);
    return downstream.filter((d) => {
      const rn = (run.nodes ?? []).find(
        (n) => n.id === d.id || n.label === d.label,
      );
      const st = String(rn?.status ?? '').toLowerCase();
      return st === 'done' || st === 'needs_review' || st === 'approved';
    });
  }, [slot, run.nodes]);

  const views = run.views ?? [];
  const nextLabel = nextStepLabel(run);
  const actionBusy = useStore((s) => s.actionBusy);
  const busyAny = Boolean(actionBusy) || Object.values(busy).some(Boolean);

  const doAction = (key: string, body: Record<string, unknown>, msg?: string) =>
    withBusy(key, () => runAction(run.id, body, { successMessage: msg }));

  const retryAllViews = () => {
    const count = views.filter((v) => !v.locked).length;
    if (count === 0) {
      useStore.getState().pushToast('info', 'All views are locked — unlock one first.');
      return;
    }
    const left =
      budgetObj && typeof budgetObj.max_paid_calls === 'number' && typeof budgetObj.paid_calls === 'number'
        ? budgetObj.max_paid_calls - budgetObj.paid_calls
        : null;
    if (
      !window.confirm(
        `Regenerate all ${count} unlocked views now?\n\nEach view is a new paid image call` +
          (left != null ? ` (up to ${count} calls; ${left} left in budget)` : '') +
          '.',
      )
    ) {
      return;
    }
    void doAction('retryAll', { action: 'retry_all_views' }, 'All views regenerated.');
  };

  const stage = String(run.status ?? '').toLowerCase();
  const canBake = ['bake', 'coverage', 'package', 'share', 'done'].includes(stage);
  const canPackage = ['package', 'share', 'done'].includes(stage);
  const canShare = ['share', 'done'].includes(stage);
  const showApprove = stage === 'needs_review';

  const hasSelection = Boolean(selectedNodeId);
  const showViews = !hasSelection || selectedNodeId === 'sequential_views' || selectedNodeId === 'registration';
  const showArt = !hasSelection || selectedNodeId === 'art_direction';

  return (
    <div className={`inspector ${embedded ? 'is-embedded' : ''}`} aria-label="Run inspector">
      {!embedded && (
        hasSelection ? (
          <div className="insp-node-bar">
            <ActionButton size="sm" variant="ghost" onClick={() => selectNode(null)}>
              ← Run controls
            </ActionButton>
            <span className="muted">Stage options only</span>
          </div>
        ) : (
          <div className="insp-cat">
            <h3>General</h3>
            <span>Run-wide controls. Click a stage node in the graph to see its options.</span>
          </div>
        )
      )}

      {/* ---- primary action (general) ------------------------------ */}
      {!hasSelection && (
        <>
      <Section title="Continue">
        <p className="insp-next-desc" aria-live="polite">
          {run.next_action
            ? run.next_action
            : 'The pipeline reports no pending action right now.'}
        </p>
        <div className="insp-primary">
          <ActionButton
            variant="primary"
            size="lg"
            busy={busy.next || Boolean(actionBusy)}
            disabled={!run.next_action || busyAny}
            title={
              run.next_action
                ? `Same as the top-bar Next button — runs the next step: ${run.next_action}`
                : 'No pending action right now.'
            }
            onClick={() => doAction('next', { action: 'next' }, 'Step advanced.')}
          >
            ▶ {nextLabel}
          </ActionButton>
        </div>
        <p className="insp-help">
          The flow runs top to bottom: geometry → look sheet → all views → PBR → bake →
          package → share. <strong>Next</strong> runs the active step. After all views are
          generated, use each view&apos;s <strong>Retry</strong> to redo only the ones you
          dislike, then continue.
        </p>
        <div className="insp-stage-actions">
          {showApprove && (
            <ActionButton
              size="sm"
              busy={busy.approve}
              title="Confirm the look sheet and continue to view generation."
              onClick={() =>
                doAction('approve', { action: 'approve_style' }, 'Style approved.')
              }
            >
              Approve style
            </ActionButton>
          )}
          <ActionButton
            size="sm"
            busy={busy.bake}
            disabled={!canBake}
            title={
              canBake
                ? 'Project the accepted views onto the UV atlas and write the final texture maps. Free and repeatable.'
                : 'Bake becomes available after PBR (or run Next through the pipeline until Surface Bake).'
            }
            onClick={() => doAction('bake', { action: 'bake' }, 'Bake started.')}
          >
            Bake
          </ActionButton>
          <ActionButton
            size="sm"
            busy={busy.package}
            disabled={!canPackage}
            title={
              canPackage
                ? 'Rebuild the deliverable: manifest.md, textures folder, contact sheet and textured preview.glb.'
                : 'Package becomes available after the bake + coverage check (or run Next).'
            }
            onClick={() =>
              doAction('package', { action: 'package' }, 'Packaging started.')
            }
          >
            Package
          </ActionButton>
          <ActionButton
            size="sm"
            busy={busy.share}
            disabled={!canShare}
            title={
              canShare
                ? 'Export the read-only static HTML report (share/) with the 3D model and textures.'
                : 'Share becomes available after packaging (or run Next).'
            }
            onClick={() => doAction('share', { action: 'share' }, 'Share folder ready.')}
          >
            Share
          </ActionButton>
          <ActionButton
            size="sm"
            variant="ghost"
            onClick={() => navigate('/queue')}
            title="Open the manual Gemini-web fallback queue — used only when the API provider fails, with no paid calls."
          >
            Web queue
          </ActionButton>
        </div>
      </Section>
        </>
      )}

      {/* ---- art direction ----------------------------------------- */}
      {showArt && (
      <Section
        title="Art direction"
        actions={
          <ActionButton
            size="sm"
            variant="primary"
            busy={busy.direction}
            disabled={!directionDirty}
            onClick={() =>
              withBusy('direction', () => saveArtDirection(run.id, direction))
            }
          >
            Save
          </ActionButton>
        }
      >
        <label className="visually-hidden" htmlFor="insp-direction">
          Art direction brief
        </label>
        <textarea
          id="insp-direction"
          className="textarea"
          rows={5}
          value={direction}
          placeholder="Describe the look, materials, wear, palette and lighting…"
          onChange={(e) => setDirection(e.target.value)}
        />
        <span className="field-hint">
          Saved with PUT /art_direction; every stage re-reads it.
        </span>
      </Section>
      )}

      {/* ---- provider / seed --------------------------------------- */}
      {!hasSelection && (
        <>
      <Section
        title="Provider & seed"
        actions={
          <ActionButton
            size="sm"
            variant="primary"
            busy={busy.settings}
            disabled={!settingsDirty}
            onClick={() =>
              withBusy('settings', () =>
                saveSettings(run.id, {
                  provider,
                  pbr_provider: pbrProvider,
                  ...(seed ? { seed: Number.isFinite(Number(seed)) ? Number(seed) : seed } : {}),
                  ...(maxCalls && Number.isFinite(Number(maxCalls))
                    ? { max_paid_calls: Number(maxCalls) }
                    : {}),
                }),
              )
            }
          >
            Save
          </ActionButton>
        }
      >
        <div className="field-row">
          <div className="field">
            <label className="field-label" htmlFor="insp-provider">Provider</label>
            <select
              id="insp-provider"
              className="input"
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
            >
              {providerOptions.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                  {p.available === false ? ' (not configured)' : ''}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="insp-pbr" title="PBR provider for roughness/metallic/AO/height maps. Changing it clears cached PBR packets and returns the run to the PBR stage.">PBR provider</label>
            <select
              id="insp-pbr"
              className="input"
              value={pbrProvider}
              onChange={(e) => setPbrProvider(e.target.value)}
            >
              <option value="derived">derived — free local heuristics</option>
              <option value="image">image — same API provider as views (AI PBR map sheet, 1 paid call/view)</option>
              <option value="fal">fal — hosted PATINA (needs FAL_KEY, paid per view)</option>
            </select>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="insp-seed">Seed</label>
            <input
              id="insp-seed"
              className="input"
              inputMode="numeric"
              value={seed}
              placeholder="random"
              onChange={(e) => setSeed(e.target.value)}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="insp-maxcalls" title="Hard cap on paid image calls for this run. Retrying views spends from this budget.">Max paid calls</label>
            <input
              id="insp-maxcalls"
              className="input"
              inputMode="numeric"
              value={maxCalls}
              placeholder="30"
              title={`Paid calls used: ${paidCallsNow ?? '—'}. Raise to allow more retries.`}
              onChange={(e) => setMaxCalls(e.target.value)}
            />
          </div>
        </div>
        <span className="field-hint">
          Budget used: {paidCallsNow ?? '—'} / {maxCallsNow || '—'} paid calls · Provider changes
          after generation may stale outputs.
          {selectedProviderInfo?.privacy_note ? ` ${selectedProviderInfo.privacy_note}` : ''}
        </span>
      </Section>
        </>
      )}

      {/* ---- selected stage (only when a node is selected) --------- */}
      {hasSelection && (
      <Section
        title={`Stage — ${slot?.label ?? selectedNodeId ?? ''}`}
      >
        {(slot || node) && (
          <div className="node-detail">
            <div className="node-detail-head">
              <span className="ft-glyph" aria-hidden="true">
                {slot?.glyph ?? '⬡'}
              </span>
              <div>
                <strong>{nodeLabel(node, slot?.label ?? selectedNodeId ?? '')}</strong>
                <div className="node-detail-sub">
                  <StatusBadge status={node?.status ?? 'pending'} />
                  {node?.provider && <span className="chip">{node.provider}</span>}
                  {node?.cost != null && (
                    <span className="chip cost">{fmtCost(node.cost) ?? '—'}</span>
                  )}
                </div>
              </div>
            </div>

            {slot && <p className="node-detail-desc">{nodeInfo(slot).detail}</p>}

            {node?.error && (
              <p className="node-error" role="alert">
                {String(node.error)}
              </p>
            )}

            {staleTargets.length > 0 && (
              <div className="stale-note" role="note">
                <strong>Re-running this stage marks stale:</strong>
                <div className="stale-chips">
                  {staleTargets.map((d) => (
                    <span key={d.id} className="chip stale">
                      {d.label}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {node?.params && <ParamsTable params={node.params as Record<string, unknown>} />}

            {(node?.inputs?.length || node?.outputs?.length) && (
              <div className="port-lists">
                <div>
                  <span className="port-label">inputs</span>
                  {normalizeSockets(node?.inputs).map((s) => (
                    <span key={`i-${s.name}`} className="chip port">{s.name} · {s.type}</span>
                  ))}
                  {(node?.inputs?.length ?? 0) === 0 && <span className="muted">none</span>}
                </div>
                <div>
                  <span className="port-label">outputs</span>
                  {normalizeSockets(node?.outputs).map((s) => (
                    <span key={`o-${s.name}`} className="chip port">{s.name} · {s.type}</span>
                  ))}
                  {(node?.outputs?.length ?? 0) === 0 && <span className="muted">none</span>}
                </div>
              </div>
            )}

            {node && normalizeArtifacts(node.artifacts).length > 0 && (
              <div className="node-artifacts">
                <span className="port-label">artifacts</span>
                <div className="node-artifact-row">
                  {normalizeArtifacts(node.artifacts).map((a) => (
                    <a
                      key={a.path + a.label}
                      className="artifact-link"
                      href={nodeArtifactHref(run.id, a.path)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <ArtifactImage
                        runId={run.id}
                        path={a.path}
                        alt={a.label}
                        fallbackText="⨯"
                      />
                      <span>{a.label}</span>
                    </a>
                  ))}
                </div>
              </div>
            )}

            {selectedNodeId === 'sequential_views' && (
              <div className="view-actions">
                <ActionButton
                  size="sm"
                  busy={busy.retryAll}
                  disabled={busyAny || views.length === 0}
                  title="Regenerate every unlocked view now (one paid image call per view)."
                  onClick={retryAllViews}
                >
                  ↻ Retry all views
                </ActionButton>
              </div>
            )}
            {selectedNodeId === 'surface_bake' && (
              <div className="view-actions">
                <ActionButton
                  size="sm"
                  busy={busy.bake}
                  disabled={!canBake || busyAny}
                  title={canBake ? 'Project accepted views onto the UV atlas into final textures (free).' : 'Available once PBR has completed.'}
                  onClick={() => doAction('bake', { action: 'bake' }, 'Bake started.')}
                >
                  ♨ Bake now
                </ActionButton>
              </div>
            )}
            {selectedNodeId === 'package' && (
              <div className="view-actions">
                <ActionButton
                  size="sm"
                  busy={busy.package}
                  disabled={!canPackage || busyAny}
                  title={canPackage ? 'Build manifest, textures, contact sheet and textured preview.glb.' : 'Available after bake + coverage check.'}
                  onClick={() => doAction('package', { action: 'package' }, 'Packaging started.')}
                >
                  ▣ Package now
                </ActionButton>
              </div>
            )}
            {selectedNodeId === 'share' && (
              <div className="view-actions">
                <ActionButton
                  size="sm"
                  busy={busy.share}
                  disabled={!canShare || busyAny}
                  title={canShare ? 'Export the static read-only HTML report into share/.' : 'Available after packaging.'}
                  onClick={() => doAction('share', { action: 'share' }, 'Share folder ready.')}
                >
                  ⤴ Export share now
                </ActionButton>
              </div>
            )}
            {selectedNodeId === 'intake' && (
              <>
                <MeshReplacePanel run={run} />
                <ViewSelectionPanel run={run} />
              </>
            )}
            {selectedNodeId === 'sequential_views' && <ViewSelectionPanel run={run} />}
            {selectedNodeId === 'pbr' && <PbrSettingsPanel run={run} />}
            {selectedNodeId === 'pbr_acceptance' && <PbrReviewPanel run={run} />}
          </div>
        )}
      </Section>
      )}

      {/* ---- views (general, sequential views, registration) -------- */}
      {showViews && (
      <Section
        title={`Views (${views.length})`}
        actions={
          views.length > 0 && (
            <>
              <span className="muted">
                {views.filter((v) => String(v.status) === 'needs_review').length} awaiting review
              </span>
              <ActionButton
                size="sm"
                busy={busy.retryAll}
                disabled={busyAny || views.length === 0}
                title="Regenerate every unlocked view now (one paid image call per view)."
                onClick={retryAllViews}
              >
                ↻ Retry all
              </ActionButton>
            </>
          )
        }
      >
        {views.length === 0 ? (
          <EmptyState
            compact
            icon="▤"
            title="No views yet"
            hint="Sequential views appear here once that stage runs."
          />
        ) : (
          <>
            <p className="insp-help">
              One image per camera, generated from its clay guide + look sheet. In the
              Views tab, compare each generated image with its clay reference;{' '}
              <strong>Retry</strong> regenerates only that view, <strong>Reject</strong>{' '}
              excludes it from baking. <strong>Registration</strong> is the silhouette
              check (IoU) between the generated image and the clay guide — not a texture.
            </p>
            <div className="view-list">
              {views.map((v) => (
                <ViewCard
                  key={v.id}
                  run={run}
                  view={v}
                  selected={selectedViewId === v.id}
                  onSelect={() => selectView(selectedViewId === v.id ? null : v.id)}
                />
              ))}
            </div>
          </>
        )}
      </Section>
      )}

      {/* ---- provenance (general only) ----------------------------- */}
      {!hasSelection && (
      <Section title="Provenance">
        <dl className="kv">
          <div className="kv-row"><dt>run id</dt><dd className="mono">{run.id}</dd></div>
          <div className="kv-row"><dt>provider</dt><dd>{run.provider ?? '—'}</dd></div>
          <div className="kv-row"><dt>created</dt><dd>{fmtTime(run.created_at)}</dd></div>
          <div className="kv-row"><dt>updated</dt><dd>{fmtTime(run.updated_at)}</dd></div>
          <div className="kv-row"><dt>mesh</dt><dd className="mono">{run.mesh_path ?? '—'}</dd></div>
          <div className="kv-row"><dt>references</dt><dd>{(run.references ?? []).length}</dd></div>
        </dl>
      </Section>
      )}
    </div>
  );
}

function nodeArtifactHref(runId: string, path: string): string {
  if (/^(https?:|data:|blob:)/i.test(path)) return path;
  return `/api/artifacts/${encodeURIComponent(runId)}/${path
    .replace(/^[\\/]+/g, '')
    .split('/')
    .map(encodeURIComponent)
    .join('/')}`;
}
