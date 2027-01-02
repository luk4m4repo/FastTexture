import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';

import {
  PIPELINE,
  VERTICAL_LAYOUT,
  buildGraph,
  buildVerticalEdges,
  focusNodeId,
  nodeInfo,
  socketColor,
  type BuiltGraph,
  type NodeDef,
} from '../graph/topology';
import { artifactUrl } from '../api';
import type { Run, RunNode, RunView } from '../types';
import {
  canonicalStatus,
  clip,
  fmtCost,
  normalizeArtifacts,
  statusLabel,
} from '../util';
import ModelViewer from './ModelViewer';

/* ------------------------------------------------------------------ */
/* vertical layout metrics                                             */
/* ------------------------------------------------------------------ */

const NODE_W = 194;
const COL_GAP = 24;
const PAD_X = 26;
const ROW_GAP = 40;
const BASE_H = 56;
const COMPACT_H = 58;
const COLS = 3;

const PREVIEW_H: Record<string, number> = {
  intake: 88,
  art_direction: 60,
  geometry_prep: 68,
  coverage_plan: 60,
  style_draft: 80,
  sequential_views: 74,
  registration: 64,
  albedo_preview: 78,
  pbr: 66,
  pbr_acceptance: 66,
  geometry_maps: 62,
  surface_bake: 78,
  coverage_repair: 66,
  package: 78,
  share: 66,
};

/** Preview height when the node actually has something to show, else null. */
function previewHeightFor(id: string, run: Run, node?: RunNode, status?: string): number | null {
  // Unexecuted nodes stay compact (no empty placeholder boxes / 404 probes);
  // the Art Direction brief is real input data and always previews.
  const st = status ?? canonicalStatus(node?.status ?? 'pending');
  if (id !== 'art_direction' && st === 'pending') return null;
  const views = run.views ?? [];
  const prepared = views.some((v) => Boolean(v.clay_path));
  switch (id) {
    case 'intake':
      return prepared ? PREVIEW_H.intake : null;
    case 'art_direction':
      return asString(run.art_direction).trim() ? PREVIEW_H.art_direction : null;
    case 'geometry_prep':
      return prepared ? PREVIEW_H.geometry_prep : null;
    case 'coverage_plan':
      return prepared ? PREVIEW_H.coverage_plan : null;
    case 'style_draft':
      return asString((run as Record<string, unknown>).style_sheet) ? PREVIEW_H.style_draft : null;
    case 'sequential_views':
      return views.some((v) => Boolean(v.generated_path))
        ? PREVIEW_H.sequential_views
        : null;
    case 'registration': {
      const hasOverlay = views.some((v) => Boolean(asRecord(v.registration)?.overlay));
      return hasOverlay ? PREVIEW_H.registration : null;
    }
    case 'albedo_preview':
      return asRecord((run as Record<string, unknown>).albedo_preview)
        ? PREVIEW_H.albedo_preview
        : null;
    case 'pbr':
    case 'pbr_acceptance':
    case 'geometry_maps': {
      const imgs = normalizeArtifacts(node?.artifacts).map((a) => a.path).filter(isImagePath);
      if (imgs.length > 0) return PREVIEW_H[id];
      if (id === 'geometry_maps' && prepared) return PREVIEW_H.geometry_maps;
      return null;
    }
    case 'surface_bake': {
      const atlas = asRecord(run.atlas);
      return asString(atlas?.BaseColor) || asString(atlas?.basecolor)
        ? PREVIEW_H.surface_bake
        : null;
    }
    case 'coverage_repair': {
      const cov = asRecord(run.coverage);
      return asString(cov?.image) || asString(cov?.heat) || asString(cov?.path)
        ? PREVIEW_H.coverage_repair
        : null;
    }
    case 'package':
    case 'share':
      return ['done'].includes(String(run.status ?? '').toLowerCase()) ||
        normalizeArtifacts(node?.artifacts).length > 0
        ? PREVIEW_H[id]
        : null;
    default:
      return normalizeArtifacts(node?.artifacts).length > 0 ? 70 : null;
  }
}

function nodeHeightFor(id: string, run: Run, node?: RunNode, status?: string): number {
  const ph = previewHeightFor(id, run, node, status);
  return ph == null ? COMPACT_H : BASE_H + ph;
}

interface LayoutPos {
  x: number;
  y: number;
  h: number;
}

function computeLayout(
  run: Run,
  heights: Map<string, number>,
  extraIds: string[],
): {
  pos: Map<string, LayoutPos>;
  width: number;
  height: number;
} {
  const width = PAD_X * 2 + COLS * NODE_W + (COLS - 1) * COL_GAP;
  const pos = new Map<string, LayoutPos>();
  const known = new Set(VERTICAL_LAYOUT.flatMap((r) => r.map((c) => c.id)));
  let y = 0;
  for (const row of VERTICAL_LAYOUT) {
    let rowH = 0;
    for (const cell of row) {
      const h = heights.get(cell.id) ?? 116;
      const x = PAD_X + cell.col * (NODE_W + COL_GAP);
      pos.set(cell.id, { x, y, h });
      rowH = Math.max(rowH, h);
    }
    y += rowH + ROW_GAP;
  }
  if (extraIds.length > 0) {
    let rowH = 0;
    extraIds.forEach((id, i) => {
      const h = heights.get(id) ?? 94;
      pos.set(id, { x: PAD_X + (i % COLS) * (NODE_W + COL_GAP), y, h });
      rowH = Math.max(rowH, h);
    });
    y += rowH + ROW_GAP;
  }
  return { pos, width, height: y };
}

/* ------------------------------------------------------------------ */
/* inline node previews                                                */
/* ------------------------------------------------------------------ */

function asRecord(v: unknown): Record<string, unknown> | null {
  return v && typeof v === 'object' && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : null;
}

function asString(v: unknown): string {
  return typeof v === 'string' ? v : '';
}

function isImagePath(p: string): boolean {
  return /\.(png|jpe?g|webp|gif|bmp)$/i.test(p);
}

function Thumb({
  run,
  path,
  label,
  className = '',
}: {
  run: Run;
  path?: string;
  label?: string;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
  }, [path]);
  if (!path || failed) {
    return (
      <div className={`ftg-thumb-empty ${className}`}>
        <span>{label ?? 'pending'}</span>
      </div>
    );
  }
  return (
    <img
      className={`ftg-img ${className}`}
      src={artifactUrl(run.id, path, run.updated_at)}
      alt={label ?? ''}
      loading="lazy"
      draggable={false}
      onError={() => setFailed(true)}
    />
  );
}

function ArtifactImages({
  run,
  node,
  max = 4,
}: {
  run: Run;
  node?: RunNode;
  max?: number;
}) {
  const imgs = normalizeArtifacts(node?.artifacts)
    .map((a) => a.path)
    .filter(isImagePath)
    .slice(0, max);
  if (imgs.length === 0) return <div className="ftg-thumb-empty">pending</div>;
  if (imgs.length === 1) return <Thumb run={run} path={imgs[0]} label="preview" />;
  return (
    <div className="ftg-thumb-grid">
      {imgs.map((p) => (
        <Thumb key={p} run={run} path={p} label="map" />
      ))}
    </div>
  );
}

function firstViewImage(views: RunView[]): string {
  for (const v of views) {
    const p = asString(v.generated_path) || asString(v.clay_path);
    if (p) return p;
  }
  return '';
}

function NodePreview({
  id,
  run,
  node,
  status,
}: {
  id: string;
  run: Run;
  node?: RunNode;
  status: string;
}) {
  const views = run.views ?? [];
  const h = previewHeightFor(id, run, node, status);
  if (h == null) return null;
  let body: ReactNode = null;

  switch (id) {
    case 'intake': {
      const prepared =
        views.some((v) => Boolean(v.clay_path)) ||
        status === 'done' ||
        !['pending'].includes(status);
      body = prepared ? (
        <div className="ftg-preview-3d nodrag nopan nowheel">
          <ModelViewer
            url={artifactUrl(run.id, 'preview/mesh.glb', run.updated_at)}
            runId={run.id}
            mode="clay"
            envIntensity={0.8}
            resetKey={0}
            label="Mesh preview"
            emptyTitle="Mesh preview"
            emptyHint="Appears after geometry prep"
            className="ftg-mini-viewer"
          />
        </div>
      ) : null;
      break;
    }
    case 'art_direction': {
      const text = asString(run.art_direction).trim();
      const refs = Array.isArray(run.references) ? run.references.length : 0;
      body = (
        <div className="ftg-prompt-wrap">
          <div className="ftg-prompt">{text ? clip(text, 210) : 'No art direction yet - click to write one'}</div>
          <div className="ftg-subline">{refs} reference{refs === 1 ? '' : 's'}</div>
        </div>
      );
      break;
    }
    case 'geometry_prep':
      body = (
        <Thumb
          run={run}
          path={views.some((v) => v.clay_path) ? 'view_packets/clay_turnaround.png' : ''}
          label="clay turnaround"
        />
      );
      break;
    case 'coverage_plan': {
      const name = asString(views[0]?.name) || asString(views[0]?.id) || 'front';
      body = (
        <Thumb
          run={run}
          path={views.length > 0 ? `view_packets/${name}/material_id.png` : ''}
          label="material ids"
        />
      );
      break;
    }
    case 'style_draft':
      body = (
        <Thumb
          run={run}
          path={asString((run as Record<string, unknown>).style_sheet)}
          label="design sheet pending"
        />
      );
      break;
    case 'sequential_views': {
      const imgs = views
        .map((v) => asString(v.generated_path) || asString(v.clay_path))
        .filter(Boolean)
        .slice(0, 4);
      body = imgs.length > 0 ? (
        <div className="ftg-thumb-grid">
          {imgs.map((p, i) => (
            <Thumb key={`${p}:${i}`} run={run} path={p} label="view" />
          ))}
        </div>
      ) : (
        <div className="ftg-thumb-empty"><span>views appear here</span></div>
      );
      break;
    }
    case 'registration': {
      let overlay = '';
      for (const v of views) {
        const reg = asRecord(v.registration);
        const ov = asString(reg?.overlay);
        if (ov) {
          overlay = ov;
          break;
        }
      }
      body = (
        <Thumb
          run={run}
          path={overlay || firstViewImage(views)}
          label="registration overlay"
        />
      );
      break;
    }
    case 'albedo_preview': {
      const ap = asRecord((run as Record<string, unknown>).albedo_preview);
      body = (
        <Thumb
          run={run}
          path={asString(ap?.map) || asString(ap?.glb)}
          label="albedo preview pending"
        />
      );
      break;
    }
    case 'pbr': {
      const imgs = normalizeArtifacts(node?.artifacts)
        .map((a) => a.path)
        .filter(isImagePath);
      body = imgs.length > 0 ? (
        <div className="ftg-thumb-grid">
          {imgs.slice(0, 4).map((p) => (
            <Thumb key={p} run={run} path={p} label="pbr map" />
          ))}
        </div>
      ) : (
        <div className="ftg-thumb-empty"><span>PBR maps pending</span></div>
      );
      break;
    }
    case 'pbr_acceptance':
      body = <ArtifactImages run={run} node={node} max={4} />;
      break;
    case 'geometry_maps': {
      const name = asString(views[0]?.name) || asString(views[0]?.id) || 'front';
      body = (
        <Thumb
          run={run}
          path={
            normalizeArtifacts(node?.artifacts).map((a) => a.path).filter(isImagePath)[0] ||
            (views.length > 0 ? `view_packets/${name}/normal.png` : '')
          }
          label="geometry maps"
        />
      );
      break;
    }
    case 'surface_bake': {
      const atlas = asRecord(run.atlas);
      body = (
        <Thumb
          run={run}
          path={asString(atlas?.BaseColor) || asString(atlas?.basecolor)}
          label="atlas pending"
        />
      );
      break;
    }
    case 'coverage_repair': {
      const cov = asRecord(run.coverage);
      body = (
        <Thumb
          run={run}
          path={asString(cov?.image) || asString(cov?.heat) || asString(cov?.path)}
          label="coverage pending"
        />
      );
      break;
    }
    case 'package':
    case 'share':
      body = (
        <Thumb
          run={run}
          path={status === 'pending' ? '' : 'package/preview.png'}
          label={id === 'package' ? 'package pending' : 'share preview'}
        />
      );
      break;
    default:
      body = <ArtifactImages run={run} node={node} max={4} />;
  }

  return (
    <div className="ftg-preview" style={{ height: h }}>
      {body}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* node                                                                */
/* ------------------------------------------------------------------ */

interface FtData {
  def: NodeDef;
  status: string;
  label: string;
  cost: string | null;
  run: Run;
  runNode?: RunNode;
  error?: string;
  provider?: string;
  stale: boolean;
  selected: boolean;
  [key: string]: unknown;
}

const STATUS_COLOR: Record<string, string> = {
  pending: '#7d766b',
  running: '#FFD43B',
  needs_review: '#FFD43B',
  failed: '#ff6b5e',
  stale: '#ff9f43',
  locked: '#c4b5fd',
  done: '#e7c65a',
};

function handleStyle(type: string): CSSProperties {
  return { background: socketColor(type), borderColor: '#141311' };
}

function FtNode({ data, selected }: NodeProps) {
  const d = data as unknown as FtData;
  const {
    def,
    status,
    label,
    cost,
    run,
    runNode,
    error,
    provider,
    stale,
    selected: sel,
  } = d;
  const isSel = sel || Boolean(selected);
  const ring = STATUS_COLOR[status] ?? STATUS_COLOR.pending;
  const pending = status === 'pending';
  const info = nodeInfo(def);
  const outType = def.outputs[0]?.type ?? 'data';

  return (
    <div
      className={`ftg-node st-${status} ${isSel ? 'is-selected' : ''} ${pending ? 'is-pending' : ''} ${stale ? 'is-stale' : ''}`}
      style={{ width: NODE_W, ['--ring' as string]: ring }}
      tabIndex={0}
      aria-label={`${label}: ${info.hint}`}
    >
      <div className="ftg-tip" role="tooltip">
        <strong>{label}</strong>
        <span>{info.hint}</span>
      </div>

      {def.inputs.length > 0 && (
        <Handle
          type="target"
          position={Position.Top}
          id="in"
          className="ftg-handle"
          style={handleStyle(def.inputs[0]?.type ?? 'data')}
          title={`input: ${def.inputs.map((s) => s.name).join(', ')}`}
        />
      )}
      <Handle
        type="source"
        position={Position.Bottom}
        id="out"
        className="ftg-handle"
        style={handleStyle(outType)}
        title={`output: ${def.outputs.map((s) => s.name).join(', ')}`}
      />
      {SIDE_IN.has(def.id) && (
        <Handle
          type="target"
          position={Position.Left}
          id="in-l"
          className="ftg-handle ftg-handle-side"
          style={handleStyle(def.inputs[0]?.type ?? 'data')}
          title="input (same row)"
        />
      )}
      {SIDE_OUT.has(def.id) && (
        <Handle
          type="source"
          position={Position.Right}
          id="out-r"
          className="ftg-handle ftg-handle-side"
          style={handleStyle(outType)}
          title="output (same row)"
        />
      )}
      {def.id === 'coverage_repair' && (
        <Handle
          type="source"
          position={Position.Left}
          id="out-loop"
          className="ftg-handle ftg-handle-side ftg-handle-loop"
          style={handleStyle(outType)}
          title="repair views loop"
        />
      )}
      {def.id === 'sequential_views' && (
        <Handle
          type="target"
          position={Position.Left}
          id="in-loop"
          className="ftg-handle ftg-handle-side ftg-handle-loop"
          style={handleStyle('views')}
          title="repair views loop"
        />
      )}

      <div className="ftg-head">
        <span className="ftg-glyph" aria-hidden="true">{def.glyph}</span>
        <span className="ftg-title">{label}</span>
        <span
          className={`ftg-dot ${status === 'running' ? 'is-live' : ''}`}
          style={{ background: ring }}
          title={statusLabel(status)}
          aria-label={`status: ${statusLabel(status)}`}
        />
      </div>

      <div className="ftg-meta">
        <span className={`ftg-status st-${status}`}>{statusLabel(status)}</span>
        {provider && <span className="ftg-provider">{provider}</span>}
        {cost && <span className="ftg-cost">{cost}</span>}
      </div>

      <NodePreview id={def.id} run={run} node={runNode} status={status} />

      {error && <div className="ftg-error">{error}</div>}
      {stale && <div className="ftg-stale-flag">stale</div>}
    </div>
  );
}

const SIDE_OUT = new Set(['sequential_views', 'albedo_preview', 'pbr_acceptance', 'package']);
const SIDE_IN = new Set(['registration', 'pbr', 'surface_bake', 'share']);

const nodeTypes = { ft: FtNode };

/* ------------------------------------------------------------------ */
/* feedback loop edge (right side, back up the workflow)               */
/* ------------------------------------------------------------------ */

function LoopBackEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  label,
  markerEnd,
  style,
}: EdgeProps) {
  // Both handles sit on the left side: route out left, straight up the left
  // margin corridor, then back in — clear of every node.
  const corridor = 12;
  const x1 = Math.min(sourceX, corridor);
  const path = [
    `M ${sourceX} ${sourceY}`,
    `H ${x1}`,
    `V ${targetY}`,
    `H ${targetX}`,
  ].join(' ');
  const midY = (sourceY + targetY) / 2;
  return (
    <>
      <path
        id={id}
        className="ftg-edge loop"
        d={path}
        fill="none"
        markerEnd={markerEnd}
        style={style}
      />
      {label != null && (
        <g transform={`translate(${corridor + 44}, ${midY})`}>
          <rect
            x={-34}
            y={-8}
            width={68}
            height={16}
            rx={4}
            className="ftg-edge-label-bg"
          />
          <text className="ftg-edge-label" textAnchor="middle" dy="3.5">
            {String(label)}
          </text>
        </g>
      )}
    </>
  );
}

const edgeTypes = { loopBack: LoopBackEdge };

/* ------------------------------------------------------------------ */
/* graph body                                                          */
/* ------------------------------------------------------------------ */

interface GraphProps {
  run: Run | null;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}

function Flow({ run, selectedId, onSelect }: GraphProps) {
  const { setCenter } = useReactFlow();
  const built: BuiltGraph = useMemo(() => buildGraph(run), [run]);
  const initRef = useRef(false);
  const lastRunId = useRef<string | undefined>(undefined);

  const extraIds = useMemo(
    () => built.extras.map((e) => e.runNode.id),
    [built.extras],
  );
  const heights = useMemo(() => {
    const m = new Map<string, number>();
    if (!run) return m;
    for (const slot of built.slots) {
      m.set(slot.def.id, nodeHeightFor(slot.def.id, run, slot.runNode, slot.status));
    }
    for (const extra of built.extras) {
      m.set(extra.runNode.id, COMPACT_H + 36);
    }
    return m;
  }, [built, run]);
  const layout = useMemo(() => {
    if (!run) return { pos: new Map<string, LayoutPos>(), width: 0, height: 0 };
    return computeLayout(run, heights, extraIds);
  }, [extraIds, heights, run]);

  const nodes: Node[] = useMemo(() => {
    if (!run) return [];
    const list: Node[] = built.slots.map((slot) => {
      const pos = layout.pos.get(slot.def.id) ?? { x: 0, y: 0, h: nodeHeightFor(slot.def.id, run, slot.runNode, slot.status) };
      const rn = slot.runNode;
      const data: FtData = {
        def: slot.def,
        status: slot.status,
        label: slot.label,
        cost: rn ? fmtCost(rn.cost) : null,
        run,
        runNode: rn,
        error: rn?.error ? String(rn.error) : undefined,
        provider: rn?.provider ? String(rn.provider) : undefined,
        stale: slot.status === 'stale',
        selected: slot.def.id === selectedId,
      };
      return {
        id: slot.def.id,
        type: 'ft',
        position: { x: pos.x, y: pos.y },
        width: NODE_W,
        height: pos.h,
        draggable: false,
        data: data as unknown as Record<string, unknown>,
      };
    });
    built.extras.forEach((extra, i) => {
      const eid = extra.runNode.id;
      const pos = layout.pos.get(eid) ?? { x: i * (NODE_W + COL_GAP), y: 0, h: 98 };
      const data: FtData = {
        def: {
          id: eid,
          label: extra.label,
          glyph: '⬡',
          hint: 'Extra stage reported by the backend.',
          inputs: [{ name: 'in', type: 'data' }],
          outputs: [{ name: 'out', type: 'data' }],
          keywords: [],
          x: 0,
          y: 0,
          dir: 'ltr',
        },
        status: extra.status,
        label: extra.label,
        cost: fmtCost(extra.runNode.cost),
        run,
        runNode: extra.runNode,
        error: extra.runNode.error ? String(extra.runNode.error) : undefined,
        provider: extra.runNode.provider ? String(extra.runNode.provider) : undefined,
        stale: extra.status === 'stale',
        selected: eid === selectedId,
      };
      list.push({
        id: eid,
        type: 'ft',
        position: { x: pos.x, y: pos.y },
        width: NODE_W,
        height: pos.h,
        draggable: false,
        data: data as unknown as Record<string, unknown>,
      });
    });
    return list;
  }, [built, layout, run, selectedId]);

  const edges: Edge[] = useMemo(() => {
    const statusById = new Map<string, string>();
    for (const slot of built.slots) statusById.set(slot.def.id, slot.status);
    for (const extra of built.extras) statusById.set(extra.runNode.id, extra.status);
    const defById = new Map(PIPELINE.map((d) => [d.id, d]));

    return buildVerticalEdges().map((spec) => {
      const targetStatus = statusById.get(spec.target) ?? 'pending';
      const sourceStatus = statusById.get(spec.source) ?? 'pending';
      const srcDef = defById.get(spec.source);
      const baseColor = socketColor(srcDef?.outputs[0]?.type ?? 'data');
      const pending = targetStatus === 'pending' || sourceStatus === 'pending';
      let stroke = '#c9b36a';
      let opacity = 0.6;
      let strokeWidth = 1.6;
      let animated = false;
      let dash: string | undefined;
      if (pending) {
        stroke = '#a79d87';
        opacity = 0.34;
        strokeWidth = 1.4;
        dash = '1.5 6';
      } else if (targetStatus === 'running') {
        stroke = '#FFD43B';
        opacity = 0.95;
        strokeWidth = 2.2;
        animated = true;
      } else if (targetStatus === 'failed') {
        stroke = '#ff6b5e';
        opacity = 0.75;
      } else if (targetStatus === 'stale') {
        stroke = '#ff9f43';
        opacity = 0.7;
        dash = '6 5';
      } else if (targetStatus === 'needs_review') {
        stroke = '#F5C518';
        opacity = 0.82;
      } else if (!pending) {
        stroke = '#e7b64b';
        opacity = 0.55;
      }
      if (spec.type === 'loopBack') {
        dash = '5 5';
        if (pending) opacity = 0.18;
      }
      const edge: Edge = {
        id: spec.id,
        source: spec.source,
        target: spec.target,
        sourceHandle: spec.sourceHandle,
        targetHandle: spec.targetHandle,
        type: spec.type === 'loopBack' ? 'loopBack' : 'smoothstep',
        animated,
        style: {
          stroke,
          strokeWidth,
          opacity,
          strokeDasharray: dash,
          filter: pending ? undefined : 'drop-shadow(0 0 4px rgba(245, 197, 24, 0.36))',
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: stroke,
          width: 12,
          height: 12,
        },
      };
      if (spec.label) edge.label = spec.label;
      return edge;
    });
  }, [built]);

  const focus = useMemo(() => {
    const f = focusNodeId(built);
    const allDone = built.slots.length > 0 && built.slots.every((s) => s.status === 'done');
    if (allDone) return 'package';
    return f ?? 'intake';
  }, [built]);

  const centerOn = useCallback(
    (nodeId: string, zoom = 0.72) => {
      const pos = layout.pos.get(nodeId);
      if (!pos) return;
      try {
        setCenter(pos.x + NODE_W / 2, pos.y + Math.min(pos.h, 220) / 2, {
          zoom,
          duration: 0,
        });
      } catch {
        /* ignore */
      }
    },
    [layout, setCenter],
  );

  const onInit = useCallback(() => {
    if (initRef.current) return;
    initRef.current = true;
    // Focus the active / next stage; the full workflow is reachable by panning.
    centerOn(focus, 0.7);
  }, [centerOn, focus]);

  useEffect(() => {
    if (!run?.id) return;
    if (lastRunId.current !== run.id) {
      lastRunId.current = run.id;
      initRef.current = false;
      const t = window.setTimeout(() => {
        if (!initRef.current) {
          initRef.current = true;
          centerOn(focus, 0.7);
        }
      }, 120);
      return () => window.clearTimeout(t);
    }
  }, [run?.id, focus, centerOn]);

  if (!run) return null;

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onInit={onInit}
      onNodeClick={(_, node) => onSelect(node.id)}
      onPaneClick={() => onSelect(null)}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable
      deleteKeyCode={null}
      proOptions={{ hideAttribution: false }}
      minZoom={0.12}
      maxZoom={1.45}
      fitView={false}
      onlyRenderVisibleElements
      aria-label="Run pipeline graph"
      className="ftg-flow"
    >
      <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="#8f8672" />
      <Controls showInteractive={false} position="bottom-left" />
    </ReactFlow>
  );
}

export default function RunGraph(props: GraphProps) {
  return (
    <div className="run-graph ftg-graph">
      <ReactFlowProvider>
        <Flow {...props} />
      </ReactFlowProvider>
    </div>
  );
}
