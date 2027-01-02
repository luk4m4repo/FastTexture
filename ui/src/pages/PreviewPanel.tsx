import { useEffect, useMemo, useState } from 'react';
import ActionButton from '../components/ActionButton';
import ArtifactImage from '../components/ArtifactImage';
import AtlasGrid, { atlasEntries } from '../components/AtlasGrid';
import EmptyState from '../components/EmptyState';
import GalleryTab from '../components/GalleryTab';
import LogList from '../components/LogList';
import ModelViewer, { type ViewerMode } from '../components/ModelViewer';
import StatusBadge from '../components/StatusBadge';
import Tabs, { type TabDef } from '../components/Tabs';
import { artifactUrl } from '../api';
import { useStore } from '../store';
import type { Run, RunView } from '../types';
import {
  canonicalStatus,
  clip,
  copyText,
  fmtCost,
  fmtPercent,
  fmtTime,
  normalizeSockets,
} from '../util';

/* ------------------------------------------------------------------ */
/* coverage                                                            */
/* ------------------------------------------------------------------ */

export function CoveragePanel({ run }: { run: Run }) {
  const coverage = run.coverage;

  if (coverage == null || coverage === '') {
    return (
      <EmptyState
        icon="◉"
        title="No coverage data yet"
        hint="Coverage heat appears after the coverage plan and repair stages run."
      />
    );
  }

  if (typeof coverage === 'number' || /^[\d.]+$/.test(String(coverage))) {
    const pct = fmtPercent(coverage) ?? '—';
    const n = Number(coverage);
    const frac = n > 0 && n <= 1 ? n * 100 : n;
    return (
      <div className="coverage-panel">
        <div className="coverage-big">{pct}</div>
        <div
          className="coverage-bar"
          role="meter"
          aria-valuenow={Math.round(frac)}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Surface coverage"
        >
          <span style={{ width: `${Math.max(0, Math.min(100, frac))}%` }} />
        </div>
        <p className="muted">Share of the mesh surface reached by the projection.</p>
      </div>
    );
  }

  if (typeof coverage === 'string') {
    return (
      <div className="coverage-panel">
        <ArtifactImage
          runId={run.id}
          path={coverage}
          version={run.updated_at}
          alt="Coverage heat map"
          fit="contain"
          fallbackText="coverage image missing"
          className="coverage-image"
        />
      </div>
    );
  }

  const rec = coverage as Record<string, unknown>;
  const pctValue =
    rec.percent ?? rec.coverage ?? rec.value ?? rec.ratio ?? rec.percent_covered;
  const image =
    (typeof rec.heat === 'string' && rec.heat) ||
    (typeof rec.image === 'string' && rec.image) ||
    (typeof rec.heat_path === 'string' && rec.heat_path) ||
    (typeof rec.path === 'string' && rec.path);
  const uncovered = Array.isArray(rec.uncovered) ? (rec.uncovered as unknown[]) : [];
  const regions = Array.isArray(rec.regions) ? (rec.regions as unknown[]) : [];
  const covered = typeof rec.covered === 'number' ? rec.covered : undefined;
  const total = typeof rec.total === 'number' ? rec.total : undefined;

  return (
    <div className="coverage-panel">
      {pctValue != null && (
        <>
          <div className="coverage-big">{fmtPercent(pctValue) ?? String(pctValue)}</div>
          <div
            className="coverage-bar"
            role="meter"
            aria-valuenow={Math.round(
              Number(pctValue) > 0 && Number(pctValue) <= 1
                ? Number(pctValue) * 100
                : Number(pctValue),
            )}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Surface coverage"
          >
            <span
              style={{
                width: `${
                  Number(pctValue) > 0 && Number(pctValue) <= 1
                    ? Number(pctValue) * 100
                    : Number(pctValue)
                }%`,
              }}
            />
          </div>
        </>
      )}
      {covered != null && total != null && (
        <p className="muted">
          {covered} / {total} regions covered
        </p>
      )}
      {image && (
        <ArtifactImage
          runId={run.id}
          path={image}
          version={run.updated_at}
          alt="Coverage heat map"
          fit="contain"
          fallbackText="coverage image missing"
          className="coverage-image"
        />
      )}
      {(uncovered.length > 0 || regions.length > 0) && (
        <div className="coverage-lists">
          {uncovered.length > 0 && (
            <div>
              <span className="port-label">uncovered</span>
              <ul>
                {uncovered.map((u, i) => (
                  <li key={i}>{typeof u === 'string' ? u : JSON.stringify(u)}</li>
                ))}
              </ul>
            </div>
          )}
          {regions.length > 0 && (
            <div>
              <span className="port-label">regions</span>
              <ul>
                {regions.map((r, i) => (
                  <li key={i}>{typeof r === 'string' ? r : JSON.stringify(r)}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {!image && uncovered.length === 0 && regions.length === 0 && (
        <pre className="json-block">{JSON.stringify(coverage, null, 2)}</pre>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* views tab (contact sheet)                                           */
/* ------------------------------------------------------------------ */

export function ViewsTab({ run }: { run: Run }) {
  const runAction = useStore((s) => s.runAction);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const views = run.views ?? [];

  if (views.length === 0) {
    return (
      <EmptyState
        icon="▤"
        title="No generated views yet"
        hint="The sequential views stage fills this sheet with clay ↔ generated pairs."
      />
    );
  }

  async function act(key: string, view: RunView, body: Record<string, unknown>, msg: string) {
    setBusyKey(key);
    try {
      await runAction(run.id, { ...body, view: view.id }, { successMessage: msg });
    } finally {
      setBusyKey(null);
    }
  }

  return (
    <div className="views-sheet">
      {views.map((view) => {
        const status = view.status ?? 'pending';
        const locked = view.locked === true;
        const key = (b: string) => `${b}:${view.id}`;
        return (
          <article key={view.id} className={`view-shot st-${canonicalStatus(status)}`}>
            <header>
              <strong>{view.name || view.id}</strong>
              <StatusBadge status={status} />
              {locked && <span className="view-lock" title="Locked">🔒</span>}
            </header>

            <div className="view-shot-pair">
              <figure>
                <ArtifactImage
                  runId={run.id}
                  path={view.clay_path}
                  version={run.updated_at}
                  alt={`Clay for ${view.name ?? view.id}`}
                  fallbackText="clay pending"
                />
                <figcaption>clay</figcaption>
              </figure>
              <figure>
                <ArtifactImage
                  runId={run.id}
                  path={view.generated_path}
                  version={run.updated_at}
                  alt={`Generated ${view.name ?? view.id}`}
                  fallbackText="generated pending"
                />
                <figcaption>generated</figcaption>
              </figure>
            </div>

            <dl className="view-facts">
              <div><dt>registration</dt><dd>{view.registration != null ? String(view.registration) : '—'}</dd></div>
              <div><dt>confidence</dt><dd>{fmtPercent(view.confidence) ?? '—'}</dd></div>
            </dl>

            {view.prompt && (
              <p className="view-prompt" title={view.prompt}>
                {clip(view.prompt, 150)}
              </p>
            )}

            <div className="view-actions">
              <ActionButton
                size="sm"
                variant="success"
                busy={busyKey === key('accept')}
                disabled={locked}
                onClick={() => act('accept', view, { action: 'accept_view' }, 'View accepted.')}
              >
                Accept
              </ActionButton>
              <ActionButton
                size="sm"
                variant="danger"
                busy={busyKey === key('reject')}
                disabled={locked}
                onClick={() => act('reject', view, { action: 'reject_view' }, 'View rejected.')}
              >
                Reject
              </ActionButton>
              <ActionButton
                size="sm"
                busy={busyKey === key('retry')}
                onClick={() => act('retry', view, { action: 'retry' }, 'Retry queued.')}
              >
                Retry
              </ActionButton>
              <ActionButton
                size="sm"
                variant="ghost"
                busy={busyKey === key('lock')}
                onClick={() =>
                  act(
                    'lock',
                    view,
                    { action: 'lock', locked: !locked },
                    locked ? 'View unlocked.' : 'View locked.',
                  )
                }
              >
                {locked ? 'Unlock' : 'Lock'}
              </ActionButton>
              <ActionButton
                size="sm"
                variant="ghost"
                icon="⧉"
                onClick={async () => {
                  const ok = await copyText(view.prompt ?? '');
                  useStore
                    .getState()
                    .pushToast(ok ? 'success' : 'error', ok ? 'Prompt copied.' : 'Copy failed.');
                }}
              >
                Copy prompt
              </ActionButton>
            </div>
          </article>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* atlas + map inspector                                               */
/* ------------------------------------------------------------------ */

export function AtlasTab({ run }: { run: Run }) {
  const selectedMap = useStore((s) => s.selectedMap);
  const selectMap = useStore((s) => s.selectMap);
  const entries = atlasEntries(run.atlas);

  useEffect(() => {
    if (!selectedMap && entries.length > 0) selectMap(entries[0].name);
    if (selectedMap && !entries.some((e) => e.name === selectedMap)) {
      selectMap(entries.length > 0 ? entries[0].name : null);
    }
  }, [entries, selectedMap, selectMap]);

  const active = entries.find((e) => e.name === selectedMap) ?? entries[0];

  return (
    <div className="atlas-layout">
      <div className="atlas-main">
        <AtlasGrid
          runId={run.id}
          atlas={run.atlas}
          selected={active?.name}
          onSelect={(name) => selectMap(name)}
          columns={entries.length === 1 ? 1 : entries.length === 2 ? 2 : 3}
        />
      </div>

      {active && (
        <aside className="map-inspector" aria-label="Map inspector">
          <h3>{active.name}</h3>
          <p className="map-hint">{active.hint}</p>
          <div className="map-preview">
            <ArtifactImage
              runId={run.id}
              path={active.path}
              version={run.updated_at}
              alt={`${active.name} full size`}
              fit="contain"
              fallbackText="missing"
            />
          </div>
          <dl className="kv">
            <div className="kv-row">
              <dt>file</dt>
              <dd className="mono" title={active.path}>{active.path}</dd>
            </div>
            <div className="kv-row">
              <dt>url</dt>
              <dd className="mono" title={artifactUrl(run.id, active.path)}>
                {clip(artifactUrl(run.id, active.path), 46)}
              </dd>
            </div>
          </dl>
          <div className="map-actions">
            <ActionButton
              size="sm"
              variant="ghost"
              icon="⧉"
              onClick={async () => {
                const ok = await copyText(active.path);
                useStore
                  .getState()
                  .pushToast(ok ? 'success' : 'error', ok ? 'Path copied.' : 'Copy failed.');
              }}
            >
              Copy path
            </ActionButton>
            <a
              className="btn btn-ghost btn-sm"
              href={artifactUrl(run.id, active.path)}
              target="_blank"
              rel="noreferrer"
            >
              Open full size ↗
            </a>
          </div>
        </aside>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* compare tab                                                         */
/* ------------------------------------------------------------------ */

interface GlbChoice {
  id: string;
  label: string;
  path: string;
}

function glbChoices(run: Run): GlbChoice[] {
  const out: GlbChoice[] = [];
  (run.bake_versions ?? []).forEach((v, i) => {
    const path =
      (typeof v.glb_path === 'string' && v.glb_path) ||
      (typeof v.glb === 'string' && v.glb) ||
      (typeof v.path === 'string' && v.path) ||
      (typeof v.preview_glb === 'string' && v.preview_glb);
    if (!path) return;
    const label =
      (typeof v.name === 'string' && v.name) ||
      (typeof v.label === 'string' && v.label) ||
      (typeof v.version === 'string' && v.version) ||
      `bake ${i + 1}`;
    out.push({ id: `v${i}`, label, path });
  });
  if (run.latest_preview_glb) {
    out.unshift({ id: 'latest', label: 'Latest preview', path: run.latest_preview_glb });
  }
  return out;
}

export function CompareTab({ run }: { run: Run }) {
  const focusVersion = useStore((s) => s.focusVersion);
  const setFocusVersion = useStore((s) => s.setFocusVersion);
  const choices = useMemo(() => glbChoices(run), [run]);

  const [left, setLeft] = useState<string>('');
  const [right, setRight] = useState<string>('latest');
  const [resetLeft, setResetLeft] = useState(0);
  const [resetRight, setResetRight] = useState(0);
  const [mode, setMode] = useState<ViewerMode>('textured');
  const [env, setEnv] = useState(1);
  const [rot, setRot] = useState(0);

  useEffect(() => {
    if (choices.length === 0) return;
    setRight((r) => (choices.some((c) => c.id === r) ? r : choices[0].id));
    setLeft((l) => {
      if (l && choices.some((c) => c.id === l)) return l;
      if (choices.length > 1) return choices[1].id;
      return choices[0].id;
    });
  }, [choices]);

  useEffect(() => {
    if (!focusVersion) return;
    if (choices.some((c) => c.id === focusVersion)) {
      setLeft(focusVersion);
      setRight('latest');
      setResetLeft((n) => n + 1);
      setResetRight((n) => n + 1);
    }
    setFocusVersion(null);
  }, [focusVersion, choices, setFocusVersion]);

  if (choices.length === 0) {
    return (
      <EmptyState
        icon="◧"
        title="Nothing to compare yet"
        hint="Once a bake or preview GLB exists, iterations show up side by side here."
      />
    );
  }

  const leftChoice = choices.find((c) => c.id === left) ?? choices[0];
  const rightChoice = choices.find((c) => c.id === right) ?? choices[0];

  const controls = (
    <div className="viewer-controls">
      <div className="seg" role="group" aria-label="Material mode">
        {(['textured', 'clay', 'wireframe'] as ViewerMode[]).map((m) => (
          <button
            key={m}
            type="button"
            className={mode === m ? 'is-active' : ''}
            aria-pressed={mode === m}
            onClick={() => setMode(m)}
          >
            {m}
          </button>
        ))}
      </div>
      <label className="slider">
        <span>env</span>
        <input
          type="range"
          min={0}
          max={2}
          step={0.05}
          value={env}
          onChange={(e) => setEnv(Number(e.target.value))}
          aria-label="Environment intensity"
        />
        <output>{env.toFixed(2)}</output>
      </label>
      <label className="slider">
        <span>rot</span>
        <input
          type="range"
          min={0}
          max={360}
          step={1}
          value={rot}
          onChange={(e) => setRot(Number(e.target.value))}
          aria-label="Environment rotation"
        />
        <output>{rot}°</output>
      </label>
    </div>
  );

  return (
    <div className="compare-wrap">
      <div className="compare-toolbar">
        <label className="field-inline">
          <span>left</span>
          <select
            className="input input-sm"
            value={leftChoice.id}
            onChange={(e) => setLeft(e.target.value)}
            aria-label="Left comparison model"
          >
            {choices.map((c) => (
              <option key={c.id} value={c.id}>{c.label}</option>
            ))}
          </select>
        </label>
        <ActionButton
          size="sm"
          variant="ghost"
          icon="⇄"
          title="Swap sides"
          onClick={() => {
            setLeft(rightChoice.id);
            setRight(leftChoice.id);
            setResetLeft((n) => n + 1);
            setResetRight((n) => n + 1);
          }}
        >
          Swap
        </ActionButton>
        <label className="field-inline">
          <span>right</span>
          <select
            className="input input-sm"
            value={rightChoice.id}
            onChange={(e) => setRight(e.target.value)}
            aria-label="Right comparison model"
          >
            {choices.map((c) => (
              <option key={c.id} value={c.id}>{c.label}</option>
            ))}
          </select>
        </label>
        <ActionButton
          size="sm"
          variant="ghost"
          icon="⌂"
          title="Reset both cameras"
          onClick={() => {
            setResetLeft((n) => n + 1);
            setResetRight((n) => n + 1);
          }}
        >
          Reset cameras
        </ActionButton>
      </div>

      {controls}

      <div className="compare-grid">
        <div className="compare-pane">
          <div className="compare-label">{leftChoice.label}</div>
          <ModelViewer
            url={artifactUrl(run.id, leftChoice.path, run.updated_at)}
            runId={run.id}
            mode={mode}
            envIntensity={env}
            envRotation={rot}
            resetKey={resetLeft}
            label={`Left model: ${leftChoice.label}`}
            emptyTitle="No GLB on this iteration"
          />
        </div>
        <div className="compare-pane">
          <div className="compare-label">{rightChoice.label}</div>
          <ModelViewer
            url={artifactUrl(run.id, rightChoice.path, run.updated_at)}
            runId={run.id}
            mode={mode}
            envIntensity={env}
            envRotation={rot}
            resetKey={resetRight}
            label={`Right model: ${rightChoice.label}`}
            emptyTitle="No GLB on this iteration"
          />
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* model tab                                                           */
/* ------------------------------------------------------------------ */

interface RemapValues {
  roughness_min: number; roughness_max: number;
  metallic_min: number; metallic_max: number;
  ao_strength: number; normal_strength: number;
  basecolor_brightness: number; basecolor_contrast: number;
}

const DEFAULT_MAP_REMAP: RemapValues = {
  roughness_min: 0, roughness_max: 1, metallic_min: 0, metallic_max: 1,
  ao_strength: 1, normal_strength: 1, basecolor_brightness: 1, basecolor_contrast: 1,
};

function remapFromRun(run: Run): RemapValues {
  const raw = (run as unknown as { settings?: { bake?: { remap?: Partial<RemapValues> } } })
    .settings?.bake?.remap ?? {};
  return { ...DEFAULT_MAP_REMAP, ...raw };
}

function ModelTab({ run }: { run: Run }) {
  const [mode, setMode] = useState<ViewerMode>('textured');
  const [env, setEnv] = useState(1);
  const [rot, setRot] = useState(0);
  const [reset, setReset] = useState(0);
  const [remap, setRemap] = useState<RemapValues>(() => remapFromRun(run));
  const [applying, setApplying] = useState(false);
  const saveSettings = useStore((s) => s.saveSettings);
  const runAction = useStore((s) => s.runAction);
  const actionBusy = useStore((s) => s.actionBusy);
  const runKey = `${run.id}:${JSON.stringify(remapFromRun(run))}`;
  useEffect(() => {
    setRemap(remapFromRun(run));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runKey]);
  const statusNow = String(run.status ?? '').toLowerCase();
  const canBakeNow = ['bake', 'coverage', 'package', 'share', 'done'].includes(statusNow);
  const remapDirty = JSON.stringify(remap) !== JSON.stringify(remapFromRun(run));
  const previewRemap = {
    roughnessMin: remap.roughness_min,
    roughnessMax: remap.roughness_max,
    metallicMin: remap.metallic_min,
    metallicMax: remap.metallic_max,
    normal: remap.normal_strength,
    ao: remap.ao_strength,
    brightness: remap.basecolor_brightness,
    contrast: remap.basecolor_contrast,
  };
  const setField = (k: keyof RemapValues, v: number) =>
    setRemap((r) => ({ ...r, [k]: v }));

  async function applyRemap() {
    setApplying(true);
    try {
      const ok = await saveSettings(run.id, { bake: { remap } });
      if (ok) {
        await runAction(run.id, { action: 'bake' }, {
          successMessage: 'Remapped maps baked — run Next through coverage/package to refresh the GLB.',
        });
      }
    } finally {
      setApplying(false);
    }
  }

  const sliders: Array<[keyof RemapValues, string, number, number, number]> = [
    ['roughness_min', 'rough min', 0, 1, 0.01],
    ['roughness_max', 'rough max', 0, 1, 0.01],
    ['metallic_min', 'metal min', 0, 1, 0.01],
    ['metallic_max', 'metal max', 0, 1, 0.01],
    ['normal_strength', 'normal ×', 0, 3, 0.05],
    ['ao_strength', 'AO ×', 0, 2, 0.05],
    ['basecolor_brightness', 'brightness', 0.2, 2, 0.02],
    ['basecolor_contrast', 'contrast', 0.2, 2, 0.02],
  ];

  return (
    <div className="model-tab">
      <div className="viewer-controls">
        <div className="seg" role="group" aria-label="Material mode">
          {(['textured', 'clay', 'wireframe'] as ViewerMode[]).map((m) => (
            <button
              key={m}
              type="button"
              className={mode === m ? 'is-active' : ''}
              aria-pressed={mode === m}
              onClick={() => setMode(m)}
            >
              {m}
            </button>
          ))}
        </div>
        <label className="slider">
          <span>env</span>
          <input
            type="range"
            min={0}
            max={2}
            step={0.05}
            value={env}
            onChange={(e) => setEnv(Number(e.target.value))}
            aria-label="Environment intensity"
          />
          <output>{env.toFixed(2)}</output>
        </label>
        <label className="slider">
          <span>rot</span>
          <input
            type="range"
            min={0}
            max={360}
            step={1}
            value={rot}
            onChange={(e) => setRot(Number(e.target.value))}
            aria-label="Environment rotation"
          />
          <output>{rot}°</output>
        </label>
        <ActionButton
          size="sm"
          variant="ghost"
          icon="⌂"
          onClick={() => setReset((n) => n + 1)}
        >
          Reset camera
        </ActionButton>
      </div>

      <details className="remap-panel" open>
        <summary>
          <span>Map remap (live preview)</span>
          <span className="muted">
            {remapDirty ? 'unsaved' : 'applied on bake'}
          </span>
        </summary>
        <div className="remap-grid">
          {sliders.map(([k, label, min, max, step]) => (
            <label key={k} className="slider remap-slider">
              <span>{label}</span>
              <input
                type="range"
                min={min}
                max={max}
                step={step}
                value={remap[k]}
                onChange={(e) => setField(k, Number(e.target.value))}
                aria-label={label}
              />
              <output>{remap[k].toFixed(2)}</output>
            </label>
          ))}
        </div>
        <div className="remap-actions">
          <ActionButton
            size="sm"
            variant="primary"
            busy={applying || Boolean(actionBusy)}
            disabled={!canBakeNow || Boolean(actionBusy) || !remapDirty}
            title="Save these remap values and re-bake (free). Bake applies them to BaseColor/Roughness/Metallic/Normal/AO maps; run Next through coverage/package to refresh the GLB."
            onClick={() => void applyRemap()}
          >
            ✓ Apply &amp; re-bake maps
          </ActionButton>
          <ActionButton
            size="sm"
            variant="ghost"
            disabled={Boolean(actionBusy)}
            onClick={() => setRemap(DEFAULT_MAP_REMAP)}
          >
            Reset values
          </ActionButton>
          <span className="muted remap-hint">
            Live preview approximates range/strength; Apply writes the exact remap into the bake maps.
            {!canBakeNow && ' Bake once first to enable Apply.'}
          </span>
        </div>
      </details>

      <ModelViewer
        url={artifactUrl(run.id, run.latest_preview_glb ?? '', run.updated_at)}
        runId={run.id}
        mode={mode}
        remap={previewRemap}
        envIntensity={env}
        envRotation={rot}
        resetKey={reset}
        label="3D model preview"
        emptyTitle="No 3D preview yet"
        emptyHint="The clay mesh appears after Geometry / View Prep; the textured GLB replaces it after PBR or bake."
      />
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* logs + provenance tab                                               */
/* ------------------------------------------------------------------ */

export function LogsTab({ run }: { run: Run }) {
  const liveEvents = useStore((s) => s.liveEvents);
  const nodes = run.nodes ?? [];
  const total = nodes.reduce((sum, n) => {
    const c = typeof n.cost === 'number' ? n.cost : parseFloat(String(n.cost ?? ''));
    return sum + (isFinite(c) ? c : 0);
  }, 0);
  const anyCost = nodes.some((n) => n.cost != null && !isNaN(parseFloat(String(n.cost))));

  return (
    <div className="logs-tab">
      <LogList logs={[...(run.logs ?? []), ...liveEvents]} maxHeight={300} />

      <div className="provenance">
        <h3>Provenance</h3>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Stage</th>
                <th scope="col">Status</th>
                <th scope="col">Provider</th>
                <th scope="col">Cost</th>
                <th scope="col">Ports</th>
              </tr>
            </thead>
            <tbody>
              {nodes.length === 0 && (
                <tr>
                  <td colSpan={5} className="muted">
                    No stage records in this run yet.
                  </td>
                </tr>
              )}
              {nodes.map((n, i) => (
                <tr key={n.id ?? i}>
                  <td>{n.label ?? n.type ?? n.id}</td>
                  <td><StatusBadge status={n.status} /></td>
                  <td>{n.provider ?? '—'}</td>
                  <td>{fmtCost(n.cost) ?? '—'}</td>
                  <td className="mono">
                    {normalizeSockets(n.inputs).map((s) => s.name).join(', ') || '—'}
                    {' → '}
                    {normalizeSockets(n.outputs).map((s) => s.name).join(', ') || '—'}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row" colSpan={3}>
                  Total paid
                </th>
                <td colSpan={2}>{anyCost ? fmtCost(total) : '—'}</td>
              </tr>
            </tfoot>
          </table>
        </div>

        <dl className="kv provenance-meta">
          <div className="kv-row"><dt>run</dt><dd className="mono">{run.id}</dd></div>
          <div className="kv-row"><dt>provider</dt><dd>{run.provider ?? '—'}</dd></div>
          <div className="kv-row"><dt>seed</dt><dd>{run.seed ?? '—'}</dd></div>
          <div className="kv-row"><dt>updated</dt><dd>{fmtTime(run.updated_at)}</dd></div>
        </dl>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* preview panel                                                       */
/* ------------------------------------------------------------------ */

interface Props {
  run: Run;
}

export default function PreviewPanel({ run }: Props) {
  const previewTab = useStore((s) => s.previewTab);
  const setPreviewTab = useStore((s) => s.setPreviewTab);

  const viewCount = (run.views ?? []).length;
  const mapCount = atlasEntries(run.atlas).length;
  const logCount = (run.logs ?? []).length;

  const tabs: TabDef[] = [
    { id: 'gallery', label: 'Gallery', icon: '⊞', badge: viewCount > 0 ? <span className="tab-count">{viewCount}</span> : undefined },
    { id: 'model', label: '3D model', icon: '⬡' },
    { id: 'compare', label: 'Iterations', icon: '◧' },
    { id: 'views', label: 'Views', icon: '▤' },
    { id: 'atlas', label: 'UV atlas', icon: '▦', badge: mapCount > 0 ? <span className="tab-count">{mapCount}</span> : undefined },
    { id: 'coverage', label: 'Coverage', icon: '◉' },
    { id: 'logs', label: 'Logs', icon: '≡', badge: logCount > 0 ? <span className="tab-count">{logCount}</span> : undefined },
  ];

  const active = tabs.some((t) => t.id === previewTab) ? previewTab : 'gallery';

  return (
    <div className="preview-panel">
      <Tabs
        tabs={tabs}
        active={active}
        onChange={setPreviewTab}
        ariaLabel="Preview sections"
        className="tabs-preview"
      />
      <div
        className="preview-body"
        role="tabpanel"
        id={`panel-${active}`}
        aria-labelledby={`tab-${active}`}
        tabIndex={0}
      >
        {active === 'gallery' && <GalleryTab run={run} />}
        {active === 'model' && <ModelTab run={run} />}
        {active === 'compare' && <CompareTab run={run} />}
        {active === 'views' && <ViewsTab run={run} />}
        {active === 'atlas' && <AtlasTab run={run} />}
        {active === 'coverage' && <CoveragePanel run={run} />}
        {active === 'logs' && <LogsTab run={run} />}
      </div>
    </div>
  );
}
