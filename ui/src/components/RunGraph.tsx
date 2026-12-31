import { useCallback, useEffect, useMemo, useRef } from 'react';
import {
  Background,
  BackgroundVariant,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MiniMap,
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
  buildEdges,
  buildGraph,
  focusNodeId,
  nodeInfo,
  socketColor,
  type BuiltGraph,
  type NodeDef,
} from '../graph/topology';
import { artifactUrl } from '../api';
import type { Run } from '../types';
import {
  canonicalStatus,
  fmtCost,
  normalizeArtifacts,
  normalizeSockets,
  statusLabel,
} from '../util';

/* ------------------------------------------------------------------ */
/* node data                                                           */
/* ------------------------------------------------------------------ */

interface FtData {
  def: NodeDef;
  status: string;
  label: string;
  cost: string | null;
  thumb?: string;
  runId?: string;
  error?: string;
  provider?: string;
  stale: boolean;
  selected: boolean;
  [key: string]: unknown;
}

const STATUS_RING: Record<string, string> = {
  pending: '#5c657a',
  running: '#4c9aff',
  needs_review: '#f5a524',
  failed: '#f31260',
  stale: '#ff7a45',
  locked: '#a78bfa',
  done: '#17c964',
};

function socketHandle(id: string, kind: 'in' | 'out', position: Position, type: string) {
  return (
    <Handle
      key={`${kind}-${id}`}
      type={kind === 'in' ? 'target' : 'source'}
      position={position}
      id={id}
      className="ft-handle"
      style={{ background: socketColor(type), borderColor: '#0b0d13' }}
      title={`${kind === 'in' ? 'input' : 'output'}: ${id} (${type})`}
    />
  );
}

function FtNode({ data, selected }: NodeProps) {
  const d = data as unknown as FtData;
  const { def, status, label, cost, thumb, runId, error, provider, stale, selected: sel } = d;
  const isSel = sel || selected;
  const ring = STATUS_RING[status] ?? STATUS_RING.pending;

  const inputs = def.inputs;
  const outputs = def.outputs;
  const info = nodeInfo(def);

  return (
    <div
      className={`ft-node st-${status} ${isSel ? 'is-selected' : ''} ${stale ? 'is-stale' : ''}`}
      style={{ ['--ring' as string]: ring }}
      tabIndex={0}
      aria-label={`${label}: ${info.hint}`}
    >
      <div className="ft-tip" role="tooltip">
        <strong>{label}</strong>
        <span>{info.hint}</span>
      </div>
      {/* typed sockets */}
      {def.dir === 'ltr' ? (
        <>
          {inputs.map((s) => socketHandle(s.name, 'in', Position.Left, s.type))}
          {outputs.map((s) => socketHandle(s.name, 'out', Position.Right, s.type))}
        </>
      ) : (
        <>
          {inputs.map((s) => socketHandle(s.name, 'in', Position.Right, s.type))}
          {outputs.map((s) => socketHandle(s.name, 'out', Position.Left, s.type))}
        </>
      )}
      {(def.extraSources ?? []).includes('bottom') &&
        socketHandle('out-down', 'out', Position.Bottom, outputs[0]?.type ?? 'data')}
      {(def.extraSources ?? []).includes('right') &&
        socketHandle('out-r', 'out', Position.Right, outputs[0]?.type ?? 'data')}
      {(def.extraTargets ?? []).includes('top') &&
        socketHandle('in-up', 'in', Position.Top, inputs[0]?.type ?? 'data')}

      <div className="ft-node-head">
        <span className="ft-glyph" aria-hidden="true">
          {def.glyph}
        </span>
        <span className="ft-title">{label}</span>
        <span
          className={`ft-dot ${status === 'running' ? 'is-live' : ''}`}
          style={{ background: ring }}
          title={statusLabel(status)}
          aria-label={`status: ${statusLabel(status)}`}
        />
      </div>

      <div className="ft-meta">
        <span className={`ft-status st-${status}`}>{statusLabel(status)}</span>
        {provider && <span className="ft-provider">{provider}</span>}
        {cost && (
          <span className="ft-cost" title="paid cost for this node">
            {cost}
          </span>
        )}
      </div>

      {thumb && (
        <div className="ft-thumb">
          <img
            src={artifactUrl(runId, thumb)}
            alt=""
            loading="lazy"
            onError={(e) => {
              // hide the strip entirely when the artifact is missing
              const parent = e.currentTarget.parentElement;
              if (parent) parent.style.display = 'none';
            }}
          />
        </div>
      )}

      {error && <div className="ft-error">{error}</div>}

      {stale && (
        <div className="ft-stale-flag" title="Marked stale by an upstream re-run">
          stale
        </div>
      )}

      <div className="ft-ports" aria-hidden="true">
        {inputs.map((s) => (
          <span key={`li-${s.name}`} className="ft-port in" style={{ color: socketColor(s.type) }}>
            {s.name}
          </span>
        ))}
        {outputs.map((s) => (
          <span key={`lo-${s.name}`} className="ft-port out" style={{ color: socketColor(s.type) }}>
            {s.name}
          </span>
        ))}
      </div>
    </div>
  );
}

const nodeTypes = { ft: FtNode };

/* ------------------------------------------------------------------ */
/* custom loop edge (coverage repair -> pbr, arcs under the row)       */
/* ------------------------------------------------------------------ */

function LoopEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  label,
  markerEnd,
  style,
}: EdgeProps) {
  const lift = 170;
  const c1x = sourceX;
  const c1y = sourceY + lift;
  const c2x = targetX + 150;
  const c2y = targetY + lift;
  const path = `M ${sourceX} ${sourceY} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${targetX} ${targetY}`;
  const midX = (sourceX + 3 * c1x + 3 * c2x + targetX) / 8;
  const midY = (sourceY + 3 * c1y + 3 * c2y + targetY) / 8;

  return (
    <>
      <path
        id={id}
        className="ft-edge loop"
        d={path}
        fill="none"
        markerEnd={markerEnd}
        style={style}
      />
      {label != null && (
        <EdgeLabelRenderer>
          <div
            className="ft-edge-label"
            style={{
              transform: `translate(-50%, -50%) translate(${midX}px, ${midY}px)`,
            }}
          >
            {label as string}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const edgeTypes = { loop: LoopEdge };

/* ------------------------------------------------------------------ */
/* graph body                                                          */
/* ------------------------------------------------------------------ */

interface GraphProps {
  run: Run | null;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}

function Flow({ run, selectedId, onSelect }: GraphProps) {
  const { fitView } = useReactFlow();
  const built: BuiltGraph = useMemo(() => buildGraph(run), [run]);
  const initRef = useRef(false);

  const nodes: Node[] = useMemo(() => {
    const list: Node[] = built.slots.map((slot) => {
      const rn = slot.runNode;
      const artifacts = rn ? normalizeArtifacts(rn.artifacts) : [];
      const thumbArtifact = artifacts.find((a) => /\.(png|jpe?g|webp|gif)$/i.test(a.path));
      const data: FtData = {
        def: slot.def,
        status: slot.status,
        label: slot.label,
        cost: rn ? fmtCost(rn.cost) : null,
        thumb: thumbArtifact?.path,
        runId: run?.id,
        error: rn?.error ? String(rn.error) : undefined,
        provider: rn?.provider ? String(rn.provider) : undefined,
        stale: slot.status === 'stale',
        selected: slot.def.id === selectedId,
      };
      return {
        id: slot.def.id,
        type: 'ft',
        position: { x: slot.def.x, y: slot.def.y },
        // Explicit dimensions let React Flow's MiniMap render node rects
        // (it reads them off the user node object, not the measured DOM).
        width: 240,
        height: 96 + (thumbArtifact ? 70 : 0) + (rn?.error ? 36 : 0),
        draggable: false,
        data: data as unknown as Record<string, unknown>,
      };
    });

    // Backend nodes that did not match a fixed slot still get a card —
    // appended below the second row, never wired into the pipeline.
    built.extras.forEach((extra, i) => {
      const extraArtifacts = normalizeArtifacts(extra.runNode.artifacts);
      const extraThumb = extraArtifacts.find((a) => /\.(png|jpe?g|webp|gif)$/i.test(a.path));
      const data: FtData = {
        def: {
          id: extra.runNode.id,
          label: extra.label,
          glyph: '⬡',
          hint: 'Extra stage reported by the backend.',
          inputs: normalizeSockets(extra.runNode.inputs),
          outputs: normalizeSockets(extra.runNode.outputs),
          keywords: [],
          x: 0,
          y: 640,
          dir: 'ltr',
        },
        status: extra.status,
        label: extra.label,
        cost: fmtCost(extra.runNode.cost),
        thumb: extraThumb?.path,
        runId: run?.id,
        error: extra.runNode.error ? String(extra.runNode.error) : undefined,
        provider: extra.runNode.provider
          ? String(extra.runNode.provider)
          : undefined,
        stale: extra.status === 'stale',
        selected: extra.runNode.id === selectedId,
      };
      list.push({
        id: extra.runNode.id,
        type: 'ft',
        position: { x: i * 280, y: 640 },
        width: 240,
        height: 96 + (extraThumb ? 70 : 0) + (extra.runNode.error ? 36 : 0),
        draggable: false,
        data: data as unknown as Record<string, unknown>,
      });
    });

    return list;
  }, [built, selectedId, run?.id]);

  const edges: Edge[] = useMemo(() => {
    const statusById = new Map<string, string>();
    for (const slot of built.slots) statusById.set(slot.def.id, slot.status);
    for (const extra of built.extras)
      statusById.set(extra.runNode.id, extra.status);

    const defById = new Map(PIPELINE.map((d) => [d.id, d]));

    return buildEdges().map((spec) => {
      const srcDef = defById.get(spec.source);
      const color = socketColor(srcDef?.outputs[0]?.type ?? 'data');
      const targetStatus = statusById.get(spec.target) ?? 'pending';
      const edge: Edge = {
        id: spec.id,
        source: spec.source,
        target: spec.target,
        sourceHandle: spec.sourceHandle,
        targetHandle: spec.targetHandle,
        type: spec.type === 'loop' ? 'loop' : 'smoothstep',
        animated: targetStatus === 'running',
        style: {
          stroke: color,
          strokeWidth: 1.6,
          opacity: spec.type === 'loop' ? 0.85 : 0.6,
          strokeDasharray: spec.type === 'loop' ? '6 5' : undefined,
        },
      };
      if (spec.label) edge.label = spec.label;
      return edge;
    });
  }, [built]);

  const focus = useMemo(() => focusNodeId(built), [built]);

  const onInit = useCallback(() => {
    if (initRef.current) return;
    initRef.current = true;
    // Focus an unfinished stage when there is one; otherwise show the whole DAG.
    const focusStatus = focus
      ? built.slots.find((s) => s.def.id === focus)?.status
      : undefined;
    const target = focus && focusStatus !== 'done' ? [{ id: focus }] : undefined;
    try {
      fitView({
        nodes: target,
        padding: target ? 0.5 : 0.16,
        maxZoom: target ? 1 : 0.85,
        duration: 0,
      });
    } catch {
      /* ignore */
    }
  }, [fitView, focus]);

  // Re-focus when the run changes entirely (new run id).
  useEffect(() => {
    initRef.current = false;
  }, [run?.id]);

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
      minZoom={0.15}
      maxZoom={1.6}
      fitView={false}
      aria-label="Run pipeline graph"
    >
      <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="#1e2433" />
      <Controls showInteractive={false} position="bottom-right" />
      <MiniMap
        pannable
        zoomable
        position="bottom-left"
        maskColor="rgba(8, 10, 16, 0.75)"
        bgColor="#0d1017"
        nodeColor={(n) => {
          const status = (n.data as unknown as FtData)?.status ?? 'pending';
          return STATUS_RING[status] ?? STATUS_RING.pending;
        }}
        nodeStrokeWidth={2}
      />
    </ReactFlow>
  );
}

export default function RunGraph(props: GraphProps) {
  return (
    <div className="run-graph">
      <ReactFlowProvider>
        <Flow {...props} />
      </ReactFlowProvider>
    </div>
  );
}
