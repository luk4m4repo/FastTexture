import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import ActionButton from '../components/ActionButton';
import EmptyState from '../components/EmptyState';
import GalleryTab from '../components/GalleryTab';
import ModelViewer, { type ViewerMode, type ViewerRemap } from '../components/ModelViewer';
import RunGraph from '../components/RunGraph';
import StatusBadge from '../components/StatusBadge';
import { api, artifactUrl } from '../api';
import { PIPELINE, buildGraph, nodeInfo } from '../graph/topology';
import { useStore, shouldAutoRefresh } from '../store';
import type { Run } from '../types';
import {
  canonicalStatus,
  clip,
  fmtCost,
  nextStepLabel,
  totalCost,
} from '../util';
import Inspector from './Inspector';
import {
  AtlasTab,
  CompareTab,
  CoveragePanel,
  LogsTab,
  ViewsTab,
} from './PreviewPanel';

/* ------------------------------------------------------------------ */
/* tiny inline icons (no external assets)                              */
/* ------------------------------------------------------------------ */

function Icon({ name, size = 16 }: { name: string; size?: number }) {
  const common = {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.8,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true,
  };
  switch (name) {
    case 'home':
      return (
        <svg {...common}>
          <path d="M3 10.5 12 3l9 7.5" />
          <path d="M5 9.5V21h14V9.5" />
          <path d="M9.5 21v-6h5v6" />
        </svg>
      );
    case 'settings':
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="3.2" />
          <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06A1.7 1.7 0 0 0 15 19.4a1.7 1.7 0 0 0-1 .6 1.7 1.7 0 0 0-.4 1.1V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-.4-1.1 1.7 1.7 0 0 0-1-.6 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-.6-1 1.7 1.7 0 0 0-1.1-.4H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.1-.4 1.7 1.7 0 0 0 .6-1 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-.6 1.7 1.7 0 0 0 .4-1.1V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 .4 1.1 1.7 1.7 0 0 0 1 .6 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.7 1.7 0 0 0 19.4 9c.24.4.42.75.6 1.1.1.3.4.55.4.9z" />
        </svg>
      );
    case 'play':
      return (
        <svg {...common} fill="currentColor" stroke="none">
          <path d="M7 4.8v14.4L19.5 12 7 4.8z" />
        </svg>
      );
    case 'fast':
      return (
        <svg {...common} fill="currentColor" stroke="none">
          <path d="M3 5.5v13L12 12 3 5.5zm8.5 0v13L20 12l-8.5-6.5z" />
        </svg>
      );
    case 'refresh':
      return (
        <svg {...common}>
          <path d="M20 11a8 8 0 1 0-2.3 6.3" />
          <path d="M20 4v7h-7" />
        </svg>
      );
    case 'close':
      return (
        <svg {...common}>
          <path d="M6 6l12 12M18 6 6 18" />
        </svg>
      );
    case 'reset':
      return (
        <svg {...common}>
          <path d="M4 4v6h6" />
          <path d="M4 10a8 8 0 1 1 2.3 7" />
        </svg>
      );
    case 'layers':
      return (
        <svg {...common}>
          <path d="m12 3 9 5-9 5-9-5 9-5z" />
          <path d="m3 13 9 5 9-5" />
        </svg>
      );
    case 'sliders':
      return (
        <svg {...common}>
          <path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" />
          <circle cx="16" cy="6" r="2" />
          <circle cx="10" cy="12" r="2" />
          <circle cx="18" cy="18" r="2" />
        </svg>
      );
    case 'chevron':
      return (
        <svg {...common}>
          <path d="m6 9 6 6 6-6" />
        </svg>
      );
    case 'target':
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="6" />
          <path d="M12 2v4M12 18v4M2 12h4M18 12h4" />
        </svg>
      );
    default:
      return null;
  }
}

function HudCorners() {
  return (
    <span className="hud-corners" aria-hidden="true">
      <span className="hud-corner tl" />
      <span className="hud-corner tr" />
      <span className="hud-corner bl" />
      <span className="hud-corner br" />
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

function asRecord(v: unknown): Record<string, unknown> | null {
  return v && typeof v === 'object' && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : null;
}

function fieldString(run: Run, key: string): string {
  const v = (run as Record<string, unknown>)[key];
  return typeof v === 'string' ? v : '';
}

function runSig(r: Run): string {
  const views = r.views ?? [];
  const albedo = asRecord((r as Record<string, unknown>).albedo_preview);
  return [
    r.status ?? '',
    fieldString(r, 'style_sheet'),
    fieldString(r, 'art_direction').length,
    views.filter((v) => Boolean(v.generated_path)).length,
    views.filter((v) => Boolean(v.pbr)).length,
    (r.bake_versions ?? []).length,
    albedo ? String(albedo.map ?? 'albedo') : '',
    r.share ? 'shared' : '',
    r.latest_preview_glb ?? '',
  ].join('|');
}

/* ------------------------------------------------------------------ */
/* top-left navigation: Home, Settings + run tabs                      */
/* ------------------------------------------------------------------ */

function TopNav({
  run,
  runs,
}: {
  run: Run | null;
  runs: Run[];
}) {
  const navigate = useNavigate();
  const tabs = useMemo(() => {
    const list = [...runs];
    if (run && !list.some((r) => r.id === run.id)) list.unshift(run);
    return list;
  }, [runs, run]);

  return (
    <div className="wb-top-left liquid-glass" role="navigation" aria-label="Workspace navigation">
      <HudCorners />
      <div className="wb-nav-buttons">
        <button
          type="button"
          className="wb-icon-btn"
          title="Home - all runs"
          aria-label="Home"
          onClick={() => navigate('/')}
        >
          <Icon name="home" />
        </button>
        <button
          type="button"
          className="wb-icon-btn"
          title="Settings"
          aria-label="Settings"
          onClick={() => navigate('/settings')}
        >
          <Icon name="settings" />
        </button>
      </div>
      <span className="wb-nav-divider" aria-hidden="true" />
      <div className="wb-run-tabs" role="tablist" aria-label="Open runs">
        {tabs.length === 0 && <span className="wb-run-tab-empty">No runs yet</span>}
        {tabs.map((r) => {
          const active = run?.id === r.id;
          const status = canonicalStatus(r.status);
          return (
            <button
              key={r.id}
              type="button"
              role="tab"
              aria-selected={active}
              className={`wb-run-tab ${active ? 'is-active' : ''}`}
              title={`${r.name || r.id} - ${status}`}
              onClick={() => {
                if (!active) navigate(`/run/${r.id}`);
              }}
            >
              <span className={`wb-run-tab-dot st-${status}`} aria-hidden="true" />
              <span className="wb-run-tab-name">{r.name || r.id}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* floating remap panel                                                */
/* ------------------------------------------------------------------ */

interface RemapValues {
  roughness_min: number;
  roughness_max: number;
  metallic_min: number;
  metallic_max: number;
  ao_strength: number;
  normal_strength: number;
  basecolor_brightness: number;
  basecolor_contrast: number;
}

const DEFAULT_REMAP: RemapValues = {
  roughness_min: 0,
  roughness_max: 1,
  metallic_min: 0,
  metallic_max: 1,
  ao_strength: 1,
  normal_strength: 1,
  basecolor_brightness: 1,
  basecolor_contrast: 1,
};

function remapFromRun(run: Run): RemapValues {
  const raw =
    (run.settings as Record<string, unknown> | undefined)?.bake as
      | Record<string, unknown>
      | undefined;
  const remap = asRecord(raw?.remap) ?? {};
  return { ...DEFAULT_REMAP, ...(remap as Partial<RemapValues>) };
}

function RemapPopover({ run, onClose }: { run: Run; onClose: () => void }) {
  const saveSettings = useStore((s) => s.saveSettings);
  const runAction = useStore((s) => s.runAction);
  const [remap, setRemap] = useState<RemapValues>(() => remapFromRun(run));
  const [applying, setApplying] = useState(false);
  const runKey = `${run.id}:${JSON.stringify(remapFromRun(run))}`;
  useEffect(() => {
    setRemap(remapFromRun(run));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runKey]);
  const saved = remapFromRun(run);
  const dirty = JSON.stringify(remap) !== JSON.stringify(saved);
  const statusNow = String(run.status ?? '').toLowerCase();
  const canBake = ['bake', 'coverage', 'package', 'share', 'done'].includes(statusNow);

  const sliders: Array<[keyof RemapValues, string, number, number, number]> = [
    ['roughness_min', 'rough min', 0, 1, 0.01],
    ['roughness_max', 'rough max', 0, 1, 0.01],
    ['metallic_min', 'metal min', 0, 1, 0.01],
    ['metallic_max', 'metal max', 0, 1, 0.01],
    ['normal_strength', 'normal x', 0, 3, 0.05],
    ['ao_strength', 'AO x', 0, 2, 0.05],
    ['basecolor_brightness', 'brightness', 0.2, 2, 0.02],
    ['basecolor_contrast', 'contrast', 0.2, 2, 0.02],
  ];

  async function apply() {
    setApplying(true);
    try {
      const ok = await saveSettings(run.id, { bake: { remap } });
      if (ok) {
        await runAction(
          run.id,
          { action: 'bake' },
          {
            successMessage:
              'Remapped maps baked - run Next through coverage/package to refresh the GLB.',
          },
        );
      }
    } finally {
      setApplying(false);
    }
  }

  return (
    <div className="wb-popover liquid-glass" role="dialog" aria-label="Map remap">
      <HudCorners />
      <div className="wb-popover-head">
        <span>Map remap</span>
        <button type="button" className="wb-icon-btn sm" aria-label="Close remap" onClick={onClose}>
          <Icon name="close" size={13} />
        </button>
      </div>
      <div className="wb-remap-grid">
        {sliders.map(([key, label, min, max, step]) => (
          <label key={key} className="wb-slider-row">
            <span>{label}</span>
            <input
              type="range"
              min={min}
              max={max}
              step={step}
              value={remap[key]}
              onChange={(e) =>
                setRemap((r) => ({ ...r, [key]: Number(e.target.value) }))
              }
            />
            <output>{remap[key].toFixed(2)}</output>
          </label>
        ))}
      </div>
      <div className="wb-popover-foot">
        <span className="wb-muted">
          {dirty ? 'unsaved' : 'applied on bake'}
        </span>
        <ActionButton
          size="sm"
          variant="ghost"
          onClick={() => setRemap(DEFAULT_REMAP)}
        >
          Reset
        </ActionButton>
        <ActionButton
          size="sm"
          variant="primary"
          busy={applying}
          disabled={!canBake || !dirty}
          title={
            canBake
              ? 'Save these remap values and re-bake the maps (free).'
              : 'Bake once first to enable apply.'
          }
          onClick={() => void apply()}
        >
          Apply + re-bake
        </ActionButton>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* viewport toolbar + compare modal                                    */
/* ------------------------------------------------------------------ */

function ViewportToolbar({
  mode,
  onMode,
  env,
  onEnv,
  rot,
  onRot,
  onReset,
  remapOpen,
  onToggleRemap,
  onOpenCompare,
}: {
  mode: ViewerMode;
  onMode: (m: ViewerMode) => void;
  env: number;
  onEnv: (n: number) => void;
  rot: number;
  onRot: (n: number) => void;
  onReset: () => void;
  remapOpen: boolean;
  onToggleRemap: () => void;
  onOpenCompare: () => void;
}) {
  return (
    <div className="wb-viewport-toolbar liquid-glass" role="toolbar" aria-label="Viewport controls">
      <HudCorners />
      <div className="wb-seg" role="group" aria-label="Material mode">
        {(['textured', 'clay', 'wireframe'] as ViewerMode[]).map((m) => (
          <button
            key={m}
            type="button"
            className={mode === m ? 'is-active' : ''}
            aria-pressed={mode === m}
            onClick={() => onMode(m)}
          >
            {m}
          </button>
        ))}
      </div>
      <span className="wb-toolbar-divider" aria-hidden="true" />
      <label className="wb-mini-slider" title="Environment intensity">
        <span>env</span>
        <input
          type="range"
          min={0}
          max={2}
          step={0.05}
          value={env}
          aria-label="Environment intensity"
          onChange={(e) => onEnv(Number(e.target.value))}
        />
      </label>
      <label className="wb-mini-slider" title="Environment rotation">
        <span>rot</span>
        <input
          type="range"
          min={0}
          max={360}
          step={1}
          value={rot}
          aria-label="Environment rotation"
          onChange={(e) => onRot(Number(e.target.value))}
        />
      </label>
      <button type="button" className="wb-tool-btn" title="Reset camera" onClick={onReset}>
        <Icon name="reset" size={14} />
        <span>Reset</span>
      </button>
      <button
        type="button"
        className={`wb-tool-btn ${remapOpen ? 'is-active' : ''}`}
        title="Live PBR map remap"
        aria-expanded={remapOpen}
        onClick={onToggleRemap}
      >
        <Icon name="sliders" size={14} />
        <span>Remap</span>
      </button>
      <button
        type="button"
        className="wb-tool-btn"
        title="Compare bake iterations"
        onClick={onOpenCompare}
      >
        <Icon name="layers" size={14} />
        <span>Iterations</span>
      </button>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* workspace tabs + floating parameters                                */
/* ------------------------------------------------------------------ */

const WORKSPACE_TABS: Array<{ id: string; label: string }> = [
  { id: 'nodegraph', label: 'Nodegraph' },
  { id: 'gallery', label: 'Gallery' },
  { id: 'views', label: 'Views' },
  { id: 'atlas', label: 'UV Atlas' },
  { id: 'coverage', label: 'Coverage' },
  { id: 'logs', label: 'Logs' },
];

function FloatingParameters({ run }: { run: Run }) {
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectNode = useStore((s) => s.selectNode);
  const [collapsed, setCollapsed] = useState(!selectedNodeId);

  useEffect(() => {
    // Expanding on selection makes the panel feel attached to the clicked node;
    // with no selection only the compact "Run parameters" header stays.
    setCollapsed(!selectedNodeId);
  }, [selectedNodeId]);

  const slot = useMemo(
    () => PIPELINE.find((d) => d.id === selectedNodeId) ?? null,
    [selectedNodeId],
  );
  const graph = useMemo(() => buildGraph(run), [run]);
  const graphSlot = selectedNodeId
    ? graph.slots.find((s) => s.def.id === selectedNodeId)
    : undefined;
  const node = selectedNodeId
    ? (run.nodes ?? []).find(
        (n) => n.id === selectedNodeId || n.label === selectedNodeId,
      )
    : undefined;

  const status = selectedNodeId
    ? canonicalStatus(node?.status ?? graphSlot?.status ?? 'pending')
    : canonicalStatus(run.status);
  const title = selectedNodeId
    ? graphSlot?.label || slot?.label || selectedNodeId
    : 'Run parameters';
  const hint = slot ? nodeInfo(slot).detail : run.next_action ?? '';

  return (
    <aside
      className={`wb-params liquid-glass ${collapsed ? 'is-collapsed' : ''} ${
        selectedNodeId ? 'is-linked' : ''
      }`}
      aria-label="Node parameters"
      data-linked-node={selectedNodeId ?? 'run'}
    >
      <HudCorners />
      <header className="wb-params-head">
        <span className="wb-params-link" aria-hidden="true">
          <Icon name="target" size={13} />
        </span>
        <div className="wb-params-title">
          <span className="wb-params-kicker">
            {selectedNodeId ? 'Node parameters' : 'Run parameters'}
          </span>
          <strong>
            {slot?.glyph ? `${slot.glyph} ` : ''}
            {title}
          </strong>
        </div>
        <StatusBadge status={status} />
        {selectedNodeId && (
          <button
            type="button"
            className="wb-icon-btn sm"
            title="Detach from node"
            aria-label="Close node parameters"
            onClick={() => selectNode(null)}
          >
            <Icon name="close" size={13} />
          </button>
        )}
        <button
          type="button"
          className={`wb-icon-btn sm wb-params-collapse ${collapsed ? 'is-collapsed' : ''}`}
          title={collapsed ? 'Expand parameters' : 'Collapse parameters'}
          aria-label={collapsed ? 'Expand parameters' : 'Collapse parameters'}
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((c) => !c)}
        >
          <Icon name="chevron" size={14} />
        </button>
      </header>
      {!collapsed && (
        <div className="wb-params-body">
          {hint && <p className="wb-params-hint">{hint}</p>}
          <Inspector key={selectedNodeId ?? 'run'} run={run} embedded />
        </div>
      )}
    </aside>
  );
}

function WorkspacePanel({ run }: { run: Run }) {
  const previewTab = useStore((s) => s.previewTab);
  const setPreviewTab = useStore((s) => s.setPreviewTab);
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectNode = useStore((s) => s.selectNode);
  const active = WORKSPACE_TABS.some((t) => t.id === previewTab)
    ? previewTab
    : 'nodegraph';
  const viewCount = (run.views ?? []).length;
  const mapCount = Object.keys(run.atlas ?? {}).length;
  const logCount = (run.logs ?? []).length;

  const badge = (id: string): ReactNode => {
    if (id === 'views' && viewCount > 0) return <span className="wb-tab-count">{viewCount}</span>;
    if (id === 'atlas' && mapCount > 0) return <span className="wb-tab-count">{mapCount}</span>;
    if (id === 'logs' && logCount > 0) return <span className="wb-tab-count">{logCount}</span>;
    return null;
  };

  return (
    <aside className="wb-workspace liquid-glass" aria-label="Workspace panel">
      <HudCorners />
      <div className="wb-workspace-tabs" role="tablist" aria-label="Workspace views">
        {WORKSPACE_TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={active === t.id}
            className={`wb-workspace-tab ${active === t.id ? 'is-active' : ''}`}
            onClick={() => setPreviewTab(t.id)}
          >
            <span>{t.label}</span>
            {badge(t.id)}
          </button>
        ))}
      </div>
      <div className="wb-workspace-body" role="tabpanel" id={`wb-panel-${active}`}>
        {active === 'nodegraph' && (
          <div className="wb-nodegraph-wrap">
            <RunGraph run={run} selectedId={selectedNodeId} onSelect={selectNode} />
            <FloatingParameters run={run} />
          </div>
        )}
        {active === 'gallery' && <GalleryTab run={run} />}
        {active === 'views' && <ViewsTab run={run} />}
        {active === 'atlas' && <AtlasTab run={run} />}
        {active === 'coverage' && <CoveragePanel run={run} />}
        {active === 'logs' && <LogsTab run={run} />}
      </div>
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
  const runs = useStore((s) => s.runs);
  const runLoading = useStore((s) => s.runLoading);
  const runError = useStore((s) => s.runError);
  const loadRun = useStore((s) => s.loadRun);
  const loadRuns = useStore((s) => s.loadRuns);
  const refreshRun = useStore((s) => s.refreshRun);
  const clearRun = useStore((s) => s.clearRun);
  const selectNode = useStore((s) => s.selectNode);
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const runAction = useStore((s) => s.runAction);
  const pushToast = useStore((s) => s.pushToast);
  const actionBusy = useStore((s) => s.actionBusy);
  const liveEvents = useStore((s) => s.liveEvents);
  const health = useStore((s) => s.health);
  const metaError = useStore((s) => s.metaError);

  const [nextBusy, setNextBusy] = useState(false);
  const [allBusy, setAllBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [mode, setMode] = useState<ViewerMode>('textured');
  const [env, setEnv] = useState(1);
  const [rot, setRot] = useState(0);
  const [resetKey, setResetKey] = useState(0);
  const [remapOpen, setRemapOpen] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);

  const busyLabel = allBusy
    ? 'Run All'
    : nextBusy
      ? 'Run Next'
      : actionBusy ?? run?.active_action ?? null;
  const activeAfter = run?.active_action_events_after ?? 0;
  const live = shouldAutoRefresh(run) || Boolean(run?.active_action) || allBusy || nextBusy;
  const liveRef = useRef(live);
  liveRef.current = live;

  /* ---- load on entry -------------------------------------------- */
  useEffect(() => {
    if (id) void loadRun(id);
  }, [id, loadRun]);

  useEffect(() => {
    if (runs.length === 0) void loadRuns();
  }, [runs.length, loadRuns]);

  useEffect(() => {
    setRemapOpen(false);
    setCompareOpen(false);
    setResetKey((n) => n + 1);
    return () => {
      clearRun();
      selectNode(null);
    };
  }, [id, clearRun, selectNode]);

  /* ---- SSE progress stream -------------------------------------- */
  useEffect(() => {
    if (!id) return;
    let lastRefresh = 0;
    const replayingActiveAction = activeAfter > 0;
    const connectedAt = Date.now() / 1000 - 1;
    const seen = new Set<string>();
    const source = api.events(id, (data) => {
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
        text = data.startsWith('{') ? '' : data;
      }
      if (text && (replayingActiveAction || tsSec == null || tsSec >= connectedAt)) {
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
    if (prevServerActive.current && !serverActive && !actionBusy && !allBusy) {
      useStore.setState({ liveEvents: [] });
    }
    prevServerActive.current = serverActive;
  }, [serverActive, actionBusy, allBusy]);

  /* ---- polling while live ---------------------------------------- */
  useEffect(() => {
    if (!live || !id) return;
    const t = window.setInterval(() => {
      if (liveRef.current) void refreshRun();
    }, 3500);
    return () => window.clearInterval(t);
  }, [live, id, refreshRun]);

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

  async function runAll() {
    if (!run || busyLabel) return;
    setAllBusy(true);
    const stopRe = /(awaiting review|conflict flagged|style review pending|no accepted views|review the look|approve the look|nothing to retry|failed)/i;
    try {
      for (let i = 0; i < 24; i++) {
        const before = await api.run(run.id);
        const bStatus = String(before.status ?? '').toLowerCase();
        if (bStatus === 'done') break;
        if (bStatus === 'failed') break;
        if (bStatus === 'needs_style_review') {
          pushToast('info', 'Style review required - approve the look sheet to continue.');
          break;
        }
        const beforeSig = runSig(before);
        let res: unknown;
        try {
          res = await api.action(run.id, { action: 'next' });
        } catch (err) {
          pushToast(
            'error',
            `Run All stopped: ${err instanceof Error ? err.message : String(err)}`,
          );
          break;
        }
        await useStore.getState().refreshRun();
        const after = useStore.getState().run;
        if (!after) break;
        const msg =
          res && typeof res === 'object' && 'message' in res
            ? String((res as Record<string, unknown>).message ?? '')
            : '';
        const aStatus = String(after.status ?? '').toLowerCase();
        if (aStatus === 'done') {
          pushToast('success', 'Run All finished - run complete.');
          break;
        }
        if (aStatus === 'failed') {
          pushToast('error', msg || 'Run failed.');
          break;
        }
        if (stopRe.test(msg)) {
          pushToast('info', msg || 'Operator review required - Run All paused.');
          break;
        }
        if (runSig(after) === beforeSig) {
          if (msg) pushToast('info', msg);
          break;
        }
      }
    } finally {
      setAllBusy(false);
      await useStore.getState().refreshRun();
      await useStore.getState().loadRuns();
    }
  }

  if (!id) {
    return (
      <div className="wb-root wb-state">
        <div className="liquid-glass wb-state-card">
          <HudCorners />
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
      </div>
    );
  }

  if (runError && !run) {
    return (
      <div className="wb-root wb-state">
        <div className="liquid-glass wb-state-card">
          <HudCorners />
          <div className="banner error" role="alert">
            <span>Could not load run: {runError}</span>
            <ActionButton size="sm" onClick={() => void loadRun(id)}>
              Retry
            </ActionButton>
          </div>
          <ActionButton onClick={() => navigate('/')}>Back to runs</ActionButton>
        </div>
      </div>
    );
  }

  if (!run) {
    return (
      <div className="wb-root wb-state" aria-busy="true">
        <div className="liquid-glass wb-state-card">
          <HudCorners />
          <div className="wb-loading-row">
            <span className="live-spinner" aria-hidden="true" />
            <span>{runLoading ? 'Loading run…' : 'Waiting for run data…'}</span>
          </div>
        </div>
      </div>
    );
  }

  const cost = totalCost(run);
  const nextLabel = nextStepLabel(run);
  const nextSub = nextLabel.replace(/^next\s*[-–—:]\s*/i, '').trim();
  const remapNow = remapFromRun(run);
  const previewRemap: ViewerRemap = {
    roughnessMin: remapNow.roughness_min,
    roughnessMax: remapNow.roughness_max,
    metallicMin: remapNow.metallic_min,
    metallicMax: remapNow.metallic_max,
    normal: remapNow.normal_strength,
    ao: remapNow.ao_strength,
    brightness: remapNow.basecolor_brightness,
    contrast: remapNow.basecolor_contrast,
  };
  const liveMessage =
    liveEvents.length > 0 ? String(liveEvents[liveEvents.length - 1].message ?? '') : '';
  const healthOk = !metaError && Boolean(health);
  const isDone = canonicalStatus(run.status) === 'done';
  const canNext = Boolean(run.next_action) && !busyLabel && !isDone;

  return (
    <div className="wb-root">
      {/* ---- full-bleed 3D viewport (the hero) ---------------------- */}
      <div className="wb-viewport" aria-label="3D model viewport">
        <ModelViewer
          url={artifactUrl(run.id, run.latest_preview_glb ?? '', run.updated_at)}
          runId={run.id}
          mode={mode}
          remap={previewRemap}
          envIntensity={env}
          envRotation={rot}
          resetKey={resetKey}
          label="3D model preview"
          emptyTitle="3D preview appears here"
          emptyHint="The clay mesh appears after Geometry Prep; the textured GLB replaces it after PBR / bake."
          className="wb-main-viewer"
        />
      </div>
      <div className="wb-vignette" aria-hidden="true" />
      <span className="wb-frame-reticle tl" aria-hidden="true" />
      <span className="wb-frame-reticle tr" aria-hidden="true" />
      <span className="wb-frame-reticle bl" aria-hidden="true" />
      <span className="wb-frame-reticle br" aria-hidden="true" />

      {/* ---- top-left navigation ------------------------------------ */}
      <TopNav run={run} runs={runs} />

      {/* ---- top-right actions -------------------------------------- */}
      <div className="wb-top-right">
        <div className="wb-status-strip liquid-glass">
          <HudCorners />
          <span
            className={`wb-health-dot ${healthOk ? 'ok' : metaError ? 'bad' : ''}`}
            title={metaError ? 'Backend unreachable' : health ? 'Backend connected' : 'Checking'}
          />
          <StatusBadge status={run.status} />
          <span className="wb-next-hint" title={run.next_action ?? ''}>
            {run.next_action || 'No pending action'}
          </span>
          {live && (
            <span className="wb-live-pill" title="Auto-refreshing while active">
              <span className="live-dot" aria-hidden="true" /> live
            </span>
          )}
          {cost != null && (
            <span className="wb-cost-chip" title="Total paid so far">
              {fmtCost(cost)}
            </span>
          )}
          <button
            type="button"
            className="wb-icon-btn sm"
            title="Refresh run"
            aria-label="Refresh run"
            onClick={() => void manualRefresh()}
          >
            <span className={refreshing ? 'wb-spin' : ''}>
              <Icon name="refresh" size={14} />
            </span>
          </button>
        </div>

        <div className="wb-action-row">
          <button
            type="button"
            className="wb-action-btn wb-action-primary"
            disabled={!canNext}
            aria-busy={nextBusy || undefined}
            title={
              run.next_action
                ? `Run the next step: ${run.next_action}`
                : 'No pending action right now.'
            }
            onClick={() => void nextStep()}
          >
            {nextBusy ? (
              <span className="spinner" aria-hidden="true" />
            ) : (
              <Icon name="play" size={17} />
            )}
            <span className="wb-action-text">
              <strong>Run Next</strong>
              <small>{isDone ? 'Complete' : nextSub || 'Ready'}</small>
            </span>
          </button>
          <button
            type="button"
            className="wb-action-btn wb-action-all"
            disabled={!run.next_action || isDone || Boolean(busyLabel)}
            aria-busy={allBusy || undefined}
            title="Automatically run every remaining step until the run completes or an operator review is needed."
            onClick={() => void runAll()}
          >
            {allBusy ? (
              <span className="spinner" aria-hidden="true" />
            ) : (
              <Icon name="fast" size={17} />
            )}
            <span className="wb-action-text">
              <strong>Run All</strong>
              <small>auto-advance</small>
            </span>
          </button>
        </div>

        {busyLabel && (
          <div className="wb-live-activity liquid-glass" role="status" aria-live="polite">
            <span className="live-spinner" aria-hidden="true" />
            <div className="wb-live-body">
              <strong>Working — {busyLabel}</strong>
              <span className="wb-live-msg">
                {liveMessage || 'Backend is running… waiting for the next progress message'}
              </span>
            </div>
            <span className="wb-live-count">
              {liveEvents.length > 0 ? `${liveEvents.length} events` : 'running'}
            </span>
          </div>
        )}

        {runError && (
          <div className="wb-inline-error liquid-glass" role="status">
            Refresh failed — showing last known state ({runError})
          </div>
        )}
      </div>

      {/* ---- viewport toolbar + floating popovers ------------------- */}
      <ViewportToolbar
        mode={mode}
        onMode={setMode}
        env={env}
        onEnv={setEnv}
        rot={rot}
        onRot={setRot}
        onReset={() => setResetKey((n) => n + 1)}
        remapOpen={remapOpen}
        onToggleRemap={() => setRemapOpen((o) => !o)}
        onOpenCompare={() => setCompareOpen(true)}
      />
      {remapOpen && <RemapPopover run={run} onClose={() => setRemapOpen(false)} />}
      {compareOpen && (
        <div className="wb-compare-modal liquid-glass" role="dialog" aria-label="Bake iterations">
          <HudCorners />
          <div className="wb-popover-head">
            <span>Iterations — compare bake versions</span>
            <button
              type="button"
              className="wb-icon-btn sm"
              aria-label="Close iterations"
              onClick={() => setCompareOpen(false)}
            >
              <Icon name="close" size={13} />
            </button>
          </div>
          <div className="wb-compare-body">
            <CompareTab run={run} />
          </div>
        </div>
      )}

      {/* ---- right-side liquid glass workspace panel ---------------- */}
      <WorkspacePanel run={run} />
    </div>
  );
}

