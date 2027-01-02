import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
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
import { PIPELINE, buildGraph } from '../graph/topology';
import { useStore, shouldAutoRefresh } from '../store';
import type { Run } from '../types';
import { canonicalStatus, clip, fmtCost, totalCost } from '../util';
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

const OPEN_RUNS_KEY = 'ft.openRuns.v1';

function readOpenRuns(): string[] | null {
  try {
    const raw = window.localStorage.getItem(OPEN_RUNS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.map(String) : null;
  } catch {
    return null;
  }
}

function saveOpenRuns(ids: string[]): void {
  try {
    window.localStorage.setItem(OPEN_RUNS_KEY, JSON.stringify(ids));
  } catch {
    /* storage unavailable - tabs simply stay in memory */
  }
}

function TopNav({ run, runs }: { run: Run | null; runs: Run[] }) {
  const navigate = useNavigate();
  const [openIds, setOpenIds] = useState<string[]>(() => readOpenRuns() ?? []);
  const seededRef = useRef(readOpenRuns() !== null);

  // Seed the tab strip with the existing runs the first time, and always add
  // the run that is currently open (ComfyUI/Photoshop-style open tabs).
  useEffect(() => {
    if (!seededRef.current && runs.length > 0) {
      seededRef.current = true;
      const ids = runs.slice(0, 6).map((r) => r.id);
      setOpenIds(ids);
      saveOpenRuns(ids);
      return;
    }
    if (run?.id) {
      setOpenIds((prev) => {
        if (prev.includes(run.id)) return prev;
        const next = [...prev, run.id];
        saveOpenRuns(next);
        return next;
      });
    }
  }, [run?.id, runs]);

  const tabs = useMemo(() => {
    const byId = new Map<string, Run>();
    for (const r of runs) byId.set(r.id, r);
    if (run) byId.set(run.id, run);
    const out: Run[] = [];
    for (const id of openIds) {
      const r = byId.get(id);
      if (r) out.push(r);
    }
    if (run && !out.some((r) => r.id === run.id)) out.push(run);
    return out;
  }, [openIds, runs, run]);

  function closeTab(id: string, e: ReactMouseEvent) {
    e.stopPropagation();
    const next = openIds.filter((x) => x !== id);
    setOpenIds(next);
    saveOpenRuns(next);
    if (id === run?.id) {
      const fallback = tabs.find((t) => t.id !== id);
      navigate(fallback ? `/run/${fallback.id}` : '/');
    }
  }

  return (
    <div className="wb-top-left" role="navigation" aria-label="Workspace navigation">
      <button
        type="button"
        className="wb-brand"
        title="Home - all runs"
        aria-label="FastTexture home"
        onClick={() => navigate('/')}
      >
        <span className="wb-brand-star" aria-hidden="true">◆</span>
        <span className="wb-brand-text">
          <strong>Fast<span>Texture</span></strong>
          <small>WORKBENCH</small>
        </span>
      </button>

      <button
        type="button"
        className="wb-nav-pill glass-pill"
        title="Settings"
        onClick={() => navigate('/settings')}
      >
        <Icon name="settings" size={14} />
        <span>Settings</span>
      </button>

      <div className="wb-run-tabs" role="tablist" aria-label="Open runs">
        {tabs.map((r) => {
          const active = run?.id === r.id;
          const status = canonicalStatus(r.status);
          return (
            <button
              key={r.id}
              type="button"
              role="tab"
              aria-selected={active}
              className={`wb-run-tab glass-pill ${active ? 'is-active' : ''}`}
              title={`${r.name || r.id} - ${status}`}
              onClick={() => {
                if (!active) navigate(`/run/${r.id}`);
              }}
            >
              <span className={`wb-run-tab-dot st-${status}`} aria-hidden="true" />
              <span className="wb-run-tab-name">{r.name || r.id}</span>
              {active && <span className="wb-run-tab-tag">[Active]</span>}
              <span
                className="wb-run-tab-x"
                role="button"
                tabIndex={-1}
                aria-label={`Close ${r.name || r.id}`}
                title="Close tab"
                onClick={(e) => closeTab(r.id, e)}
              >
                <Icon name="close" size={10} />
              </span>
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
  const [menuOpen, setMenuOpen] = useState(false);
  return (
    <div className="wb-viewport-toolbar" role="toolbar" aria-label="Viewport controls">
      <div className="wb-seg glass-pill" role="group" aria-label="Material mode">
        {(['textured', 'clay', 'wireframe'] as ViewerMode[]).map((m) => (
          <button
            key={m}
            type="button"
            className={mode === m ? 'is-active' : ''}
            aria-pressed={mode === m}
            onClick={() => onMode(m)}
          >
            {m[0].toUpperCase() + m.slice(1)}
          </button>
        ))}
      </div>
      <div className="wb-viewport-menu-wrap">
        <button
          type="button"
          className={`wb-menu-btn glass-pill ${menuOpen ? 'is-active' : ''}`}
          title="Viewport controls"
          aria-label="Viewport controls"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((o) => !o)}
        >
          <Icon name="sliders" size={15} />
        </button>
        {menuOpen && (
          <div className="wb-viewport-menu liquid-glass" role="dialog" aria-label="Viewport settings">
            <HudCorners />
            <label className="wb-slider-row">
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
              <output>{env.toFixed(2)}</output>
            </label>
            <label className="wb-slider-row">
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
              <output>{rot}°</output>
            </label>
            <div className="wb-menu-actions">
              <button
                type="button"
                className="wb-tool-btn"
                onClick={() => {
                  onReset();
                  setMenuOpen(false);
                }}
              >
                <Icon name="reset" size={14} />
                <span>Reset camera</span>
              </button>
              <button
                type="button"
                className={`wb-tool-btn ${remapOpen ? 'is-active' : ''}`}
                onClick={() => {
                  onToggleRemap();
                  setMenuOpen(false);
                }}
              >
                <Icon name="sliders" size={14} />
                <span>Map remap</span>
              </button>
              <button
                type="button"
                className="wb-tool-btn"
                onClick={() => {
                  onOpenCompare();
                  setMenuOpen(false);
                }}
              >
                <Icon name="layers" size={14} />
                <span>Iterations</span>
              </button>
            </div>
          </div>
        )}
      </div>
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

const PARAMS_SIZE_KEY = 'ft.paramsSize.v1';

function readParamsSize(): { w: number; h: number | null } | null {
  try {
    const raw = window.localStorage.getItem(PARAMS_SIZE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { w?: unknown; h?: unknown };
    if (typeof parsed.w === 'number' && parsed.w > 0) {
      return {
        w: parsed.w,
        h: typeof parsed.h === 'number' && parsed.h > 0 ? parsed.h : null,
      };
    }
  } catch {
    /* ignore */
  }
  return null;
}

function FloatingParameters({ run }: { run: Run }) {
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectNode = useStore((s) => s.selectNode);
  const [collapsed, setCollapsed] = useState(!selectedNodeId);
  const [size, setSize] = useState<{ w: number; h: number | null } | null>(() =>
    readParamsSize(),
  );
  const sizeRef = useRef(size);
  sizeRef.current = size;
  const panelRef = useRef<HTMLElement>(null);

  useEffect(() => {
    // Expanding on selection makes the panel feel attached to the clicked node;
    // with no selection only the compact "Run parameters" header stays.
    setCollapsed(!selectedNodeId);
  }, [selectedNodeId]);

  function onResizeStart(e: ReactPointerEvent<HTMLDivElement>) {
    const el = panelRef.current;
    if (!el) return;
    e.preventDefault();
    e.stopPropagation();
    const startX = e.clientX;
    const startY = e.clientY;
    const startW = el.offsetWidth;
    const startH = el.offsetHeight;
    const parentH = el.parentElement?.clientHeight ?? window.innerHeight;
    const maxH = Math.max(160, parentH - 24);
    const move = (ev: PointerEvent) => {
      const w = Math.max(252, Math.min(640, startW - (ev.clientX - startX)));
      const h = Math.max(150, Math.min(maxH, startH + (ev.clientY - startY)));
      setSize({ w, h });
    };
    const up = () => {
      document.body.classList.remove('is-resizing');
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      try {
        if (sizeRef.current) {
          window.localStorage.setItem(PARAMS_SIZE_KEY, JSON.stringify(sizeRef.current));
        }
      } catch {
        /* storage unavailable */
      }
    };
    document.body.classList.add('is-resizing');
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  }

  const panelStyle =
    !collapsed && size
      ? { width: size.w, height: size.h ?? undefined }
      : undefined;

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
    : run.name || run.id || 'Run';
  return (
    <aside
      ref={panelRef}
      className={`wb-params liquid-glass ${collapsed ? 'is-collapsed' : ''} ${
        selectedNodeId ? 'is-linked' : ''
      }`}
      style={panelStyle}
      aria-label="Node parameters"
      data-linked-node={selectedNodeId ?? 'run'}
    >
      <HudCorners />
      <header className="wb-params-head">
        <div className="wb-params-title">
          <span className="wb-params-kicker">
            {selectedNodeId ? 'NODE PARAMETERS //' : 'RUN PARAMETERS //'}
          </span>
          <strong>{slot?.glyph ? `${slot.glyph} ` : ''}{title}</strong>
          <span
            className={`wb-params-status st-${status}`}
            title={`status: ${status}`}
            aria-label={`status: ${status}`}
          />
        </div>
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
      </header>
      {!collapsed && (
        <div className="wb-params-body">
          <Inspector key={selectedNodeId ?? 'run'} run={run} embedded />
        </div>
      )}
      {!collapsed && (
        <div
          className="wb-resize-handle params-resize"
          role="separator"
          aria-label="Resize parameters panel"
          title="Drag to resize parameters"
          onPointerDown={onResizeStart}
        />
      )}
    </aside>
  );
}

const WORKSPACE_TITLES: Record<string, string> = {
  nodegraph: 'NODE GRAPH',
  gallery: 'GALLERY',
  views: 'VIEWS',
  atlas: 'UV ATLAS',
  coverage: 'COVERAGE',
  logs: 'LOGS',
};

function WorkspacePanel({
  run,
  width,
  onResizeStart,
}: {
  run: Run;
  width: number;
  onResizeStart: (e: ReactPointerEvent<HTMLDivElement>) => void;
}) {
  const previewTab = useStore((s) => s.previewTab);
  const setPreviewTab = useStore((s) => s.setPreviewTab);
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectNode = useStore((s) => s.selectNode);
  const refreshRun = useStore((s) => s.refreshRun);
  const pushToast = useStore((s) => s.pushToast);
  const [menuOpen, setMenuOpen] = useState(false);
  const active = WORKSPACE_TABS.some((t) => t.id === previewTab)
    ? previewTab
    : 'nodegraph';
  const viewCount = (run.views ?? []).length;
  const mapCount = Object.keys(run.atlas ?? {}).length;
  const logCount = (run.logs ?? []).length;
  const cost = totalCost(run);

  const badge = (id: string): ReactNode => {
    if (id === 'views' && viewCount > 0) return <span className="wb-tab-count">{viewCount}</span>;
    if (id === 'atlas' && mapCount > 0) return <span className="wb-tab-count">{mapCount}</span>;
    if (id === 'logs' && logCount > 0) return <span className="wb-tab-count">{logCount}</span>;
    return null;
  };

  return (
    <aside
      className="wb-workspace liquid-glass"
      style={{ width }}
      aria-label="Workspace panel"
    >
      <div
        className="wb-resize-handle ws-resize"
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize workspace panel"
        title="Drag to resize workspace"
        onPointerDown={onResizeStart}
      />
      <div className="wb-workspace-head">
        <div className="wb-workspace-title" title={`${WORKSPACE_TITLES[active]} // ${run.name || run.id}`}>
          <span className="wb-workspace-kicker">{WORKSPACE_TITLES[active]}</span>
          <span className="wb-workspace-sep">//</span>
          <span className="wb-workspace-run">{run.name || run.id}</span>
          {active === 'nodegraph' && <span className="wb-workspace-suffix">Workflow</span>}
        </div>
        <div className="wb-workspace-head-right">
          {cost != null && <span className="wb-head-cost" title="Total paid so far">{fmtCost(cost)}</span>}
          <StatusBadge status={run.status} />
          <div className="wb-head-menu-wrap">
            <button
              type="button"
              className="wb-icon-btn sm"
              aria-label="Run options"
              title="Run options"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((o) => !o)}
            >
              <span className="wb-ellipsis" aria-hidden="true">···</span>
            </button>
            {menuOpen && (
              <div className="wb-head-menu liquid-glass" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    void refreshRun();
                    pushToast('info', 'Run refreshed.');
                  }}
                >
                  Refresh run
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    navigator.clipboard?.writeText(run.id).then(
                      () => pushToast('success', 'Run id copied.'),
                      () => pushToast('error', 'Could not copy run id.'),
                    );
                  }}
                >
                  Copy run id
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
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
      <div
        className={`wb-workspace-body ${active === 'nodegraph' ? 'is-graph' : ''}`}
        role="tabpanel"
        id={`wb-panel-${active}`}
      >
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
  const [wsWidth, setWsWidth] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem('ft.wsWidth.v1'));
      if (Number.isFinite(saved) && saved >= 400) return saved;
    } catch {
      /* ignore */
    }
    return Math.round(Math.min(940, Math.max(560, window.innerWidth * 0.485)));
  });
  const wsWidthRef = useRef(wsWidth);
  wsWidthRef.current = wsWidth;

  function clampWs(w: number): number {
    const min = 400;
    const max = Math.max(min, window.innerWidth - 340);
    return Math.round(Math.min(max, Math.max(min, w)));
  }

  useEffect(() => {
    const onWinResize = () => setWsWidth((w) => clampWs(w));
    window.addEventListener('resize', onWinResize);
    try {
      window.localStorage.setItem('ft.wsWidth.v1', String(wsWidth));
    } catch {
      /* ignore */
    }
    return () => window.removeEventListener('resize', onWinResize);
  }, [wsWidth]);

  function startWorkspaceResize(e: ReactPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    const startX = e.clientX;
    const startW = wsWidthRef.current;
    const move = (ev: PointerEvent) => {
      setWsWidth(clampWs(startW + (startX - ev.clientX)));
    };
    const up = () => {
      document.body.classList.remove('is-resizing');
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    document.body.classList.add('is-resizing');
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  }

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
          rightInset={wsWidth + 20}
          label="3D model preview"
          emptyTitle="3D preview appears here"
          emptyHint="The clay mesh appears after Geometry Prep; the textured GLB replaces it after PBR / bake."
          className="wb-main-viewer"
        />
      </div>
      <div className="wb-vignette" aria-hidden="true" />

      {/* ---- top-left navigation ------------------------------------ */}
      <TopNav run={run} runs={runs} />

      {/* ---- top-right actions -------------------------------------- */}
      <div className="wb-top-right">
        <button
          type="button"
          className="wb-top-action wb-top-next glass-pill"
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
            <Icon name="play" size={14} />
          )}
          <span>Run Next</span>
        </button>
        <button
          type="button"
          className="wb-top-action wb-top-all"
          disabled={!run.next_action || isDone || Boolean(busyLabel)}
          aria-busy={allBusy || undefined}
          title="Automatically run every remaining step until the run completes or an operator review is needed."
          onClick={() => void runAll()}
        >
          {allBusy ? (
            <span className="spinner" aria-hidden="true" />
          ) : (
            <Icon name="fast" size={14} />
          )}
          <span>Run All</span>
        </button>
        <span
          className={`wb-connected glass-pill ${healthOk ? 'is-ok' : metaError ? 'is-bad' : ''}`}
          title={`${healthOk ? 'Backend connected' : metaError ? 'Backend unreachable' : 'Connecting'}${cost != null ? ` · spent ${fmtCost(cost)}` : ''}${run.next_action ? ` · next: ${run.next_action}` : ''}`}
        >
          <span className="wb-health-dot" aria-hidden="true" />
          <span>{healthOk ? 'Connected' : metaError ? 'Offline' : 'Connecting'}</span>
        </span>

        {busyLabel && (
          <div className="wb-live-activity liquid-glass" role="status" aria-live="polite">
            <span className="live-spinner" aria-hidden="true" />
            <div className="wb-live-body">
              <strong>Working — {busyLabel}</strong>
              <span className="wb-live-msg">
                {liveMessage || 'Backend is running… waiting for the next progress message'}
              </span>
            </div>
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
      <WorkspacePanel run={run} width={wsWidth} onResizeStart={startWorkspaceResize} />
    </div>
  );
}

