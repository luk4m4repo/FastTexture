// Controlled pipeline topology for the FastTexture run graph.
// Exactly the 13 fixed stages; no arbitrary/code nodes are ever created.
// Run nodes from the backend are matched onto these slots by id/label/type.

import type { Run, RunNode, SocketRef } from '../types';
import { canonicalStatus, norm, nodeLabel } from '../util';

export type FlowDir = 'ltr' | 'rtl';

export interface NodeDef {
  id: string;
  label: string;
  glyph: string;
  hint: string;
  inputs: SocketRef[];
  outputs: SocketRef[];
  keywords: string[];
  x: number;
  y: number;
  dir: FlowDir;
  /** extra handle positions rendered on this node */
  extraSources?: Array<'bottom' | 'right' | 'left'>;
  extraTargets?: Array<'top' | 'left' | 'right'>;
}

const ROW1_Y = 0;
const ROW2_Y = 300;
const COL_W = 280;
const NODE_W = 240;

/** Main chain, in pipeline order. */
export const PIPELINE: NodeDef[] = [
  {
    id: 'intake',
    label: 'Intake',
    glyph: '⤓',
    hint: 'Mesh + reference uploads land here.',
    inputs: [],
    outputs: [
      { name: 'mesh', type: 'mesh' },
      { name: 'refs', type: 'image' },
    ],
    keywords: ['intake', 'upload', 'input', 'importmesh'],
    x: 0,
    y: ROW1_Y,
    dir: 'ltr',
  },
  {
    id: 'art_direction',
    label: 'Art Direction',
    glyph: '✦',
    hint: 'Creative brief, look & feel, prompt seed.',
    inputs: [{ name: 'mesh', type: 'mesh' }],
    outputs: [{ name: 'direction', type: 'direction' }],
    keywords: ['artdirection', 'direction', 'brief', 'prompt', 'styledna'],
    x: COL_W,
    y: ROW1_Y,
    dir: 'ltr',
  },
  {
    id: 'geometry_prep',
    label: 'Geometry Prep',
    glyph: '◈',
    hint: 'Scale, orientation, UV sanity, decimation.',
    inputs: [
      { name: 'direction', type: 'direction' },
      { name: 'mesh', type: 'mesh' },
    ],
    outputs: [{ name: 'mesh', type: 'mesh' }],
    keywords: ['geometryprep', 'geomprep', 'prep', 'normalize', 'uvprep'],
    x: COL_W * 2,
    y: ROW1_Y,
    dir: 'ltr',
  },
  {
    id: 'coverage_plan',
    label: 'Coverage Plan',
    glyph: '⌗',
    hint: 'Splits the surface into paintable regions.',
    inputs: [{ name: 'mesh', type: 'mesh' }],
    outputs: [{ name: 'plan', type: 'plan' }],
    keywords: ['coverageplan', 'coverage', 'plan', 'atlasplan', 'regions'],
    x: COL_W * 3,
    y: ROW1_Y,
    dir: 'ltr',
  },
  {
    id: 'style_draft',
    label: 'Style Draft',
    glyph: '◍',
    hint: 'First look-development pass for approval.',
    inputs: [{ name: 'plan', type: 'plan' }],
    outputs: [{ name: 'style', type: 'style' }],
    keywords: ['styledraft', 'style', 'draft', 'lookdev', 'stylepass'],
    x: COL_W * 4,
    y: ROW1_Y,
    dir: 'ltr',
  },
  {
    id: 'sequential_views',
    label: 'Sequential Views',
    glyph: '▤',
    hint: 'Turntable views generated one by one.',
    inputs: [{ name: 'style', type: 'style' }],
    outputs: [{ name: 'views', type: 'views' }],
    keywords: ['sequentialviews', 'views', 'turntable', 'renders', 'camera'],
    x: COL_W * 5,
    y: ROW1_Y,
    dir: 'ltr',
  },
  {
    id: 'registration',
    label: 'Registration',
    glyph: '⧉',
    hint: 'Aligns generated views back onto the mesh.',
    inputs: [{ name: 'views', type: 'views' }],
    outputs: [{ name: 'registration', type: 'registration' }],
    keywords: ['registration', 'register', 'align', 'projection'],
    x: COL_W * 6,
    y: ROW1_Y,
    dir: 'ltr',
    extraSources: ['bottom'],
  },
  {
    id: 'pbr',
    label: 'PBR',
    glyph: '◆',
    hint: 'BaseColor / Roughness / Metallic / Normal / AO.',
    inputs: [{ name: 'registration', type: 'registration' }],
    outputs: [{ name: 'glb', type: 'glb' }],
    keywords: ['pbr', 'materials', 'textures', 'mapsGen'],
    x: COL_W * 6,
    y: ROW2_Y,
    dir: 'rtl',
    extraTargets: ['top'],
  },
  {
    id: 'geometry_maps',
    label: 'Geometry Maps',
    glyph: '▨',
    hint: 'Normal, AO and curvature from geometry.',
    inputs: [{ name: 'glb', type: 'glb' }],
    outputs: [{ name: 'maps', type: 'maps' }],
    keywords: ['geometrymaps', 'geomaps', 'normal', 'ao', 'curvature', 'bakegeom'],
    x: COL_W * 5,
    y: ROW2_Y,
    dir: 'rtl',
  },
  {
    id: 'surface_bake',
    label: 'Surface Bake',
    glyph: '♨',
    hint: 'Bakes the projected detail into final maps.',
    inputs: [{ name: 'maps', type: 'maps' }],
    outputs: [{ name: 'glb', type: 'glb' }],
    keywords: ['surfacebake', 'bake', 'baking'],
    x: COL_W * 4,
    y: ROW2_Y,
    dir: 'rtl',
  },
  {
    id: 'coverage_repair',
    label: 'Coverage Repair',
    glyph: '⟲',
    hint: 'Fills gaps the projection could not reach.',
    inputs: [{ name: 'glb', type: 'glb' }],
    outputs: [{ name: 'glb', type: 'glb' }],
    keywords: ['coveragerepair', 'repair', 'gaps', 'fillholes'],
    x: COL_W * 3,
    y: ROW2_Y,
    dir: 'rtl',
    extraSources: ['right'],
  },
  {
    id: 'package',
    label: 'Package',
    glyph: '▣',
    hint: 'Collects GLB + maps into a deliverable folder.',
    inputs: [{ name: 'glb', type: 'glb' }],
    outputs: [{ name: 'package', type: 'package' }],
    keywords: ['package', 'export', 'bundle', 'deliverable'],
    x: COL_W * 2,
    y: ROW2_Y,
    dir: 'rtl',
  },
  {
    id: 'share',
    label: 'Share',
    glyph: '⤴',
    hint: 'Publishes a read-only static report.',
    inputs: [{ name: 'package', type: 'package' }],
    outputs: [{ name: 'link', type: 'link' }],
    keywords: ['share', 'publish', 'report'],
    x: COL_W,
    y: ROW2_Y,
    dir: 'rtl',
  },
];

export interface EdgeSpec {
  id: string;
  source: string;
  target: string;
  sourceHandle: string;
  targetHandle: string;
  type: string;
  label?: string;
  loop?: boolean;
}

/**
 * Build the fixed edge list: the main chain plus two structural extras
 * (registration -> pbr drops vertically between rows; coverage_repair
 * re-enters pbr through a dashed loop under the second row).
 * Handle ids are stable; their positions come from each node's flow dir.
 */
export function buildEdges(): EdgeSpec[] {
  const edges: EdgeSpec[] = [];
  for (let i = 0; i < PIPELINE.length - 1; i++) {
    const src = PIPELINE[i];
    const tgt = PIPELINE[i + 1];

    // registration -> pbr travels vertically between the two rows.
    if (src.id === 'registration' && tgt.id === 'pbr') {
      edges.push({
        id: `${src.id}->${tgt.id}`,
        source: src.id,
        target: tgt.id,
        sourceHandle: 'out-down',
        targetHandle: 'in-up',
        type: 'smoothstep',
      });
      continue;
    }

    edges.push({
      id: `${src.id}->${tgt.id}`,
      source: src.id,
      target: tgt.id,
      sourceHandle: 'out',
      targetHandle: 'in',
      type: 'smoothstep',
    });
  }

  // Repair loop: coverage_repair's right-side source back into pbr.
  edges.push({
    id: 'coverage_repair->pbr(loop)',
    source: 'coverage_repair',
    target: 'pbr',
    sourceHandle: 'out-r',
    targetHandle: 'in',
    type: 'loop',
    label: 're-run',
  });

  return edges;
}

/* ------------------------------------------------------------------ */
/* matching backend run nodes onto the fixed slots                     */
/* ------------------------------------------------------------------ */

export interface GraphNodeView {
  def: NodeDef;
  runNode?: RunNode;
  status: string;
  label: string;
}

export interface GraphExtra {
  runNode: RunNode;
  status: string;
  label: string;
}

export interface BuiltGraph {
  slots: GraphNodeView[];
  extras: GraphExtra[];
}

function matches(def: NodeDef, node: RunNode): number {
  const id = norm(node.id);
  const label = norm(node.label);
  const type = norm(node.type);
  if (id === def.id) return 100;
  if (label && label === norm(def.label)) return 90;
  if (type && type === def.id) return 80;
  let best = 0;
  for (const kw of def.keywords) {
    const k = norm(kw);
    if (!k) continue;
    if (id === k) best = Math.max(best, 70);
    else if (id.includes(k)) best = Math.max(best, 60);
    if (label && label.includes(k)) best = Math.max(best, 55);
    if (type && type.includes(k)) best = Math.max(best, 50);
  }
  return best;
}

function fallbackStatus(run: Run): string {
  const c = canonicalStatus(run.status);
  if (c === 'done') return 'done';
  if (c === 'failed') return 'failed';
  if (c === 'needs_review') return 'needs_review';
  if (c === 'running') return 'running';
  return 'pending';
}

export function buildGraph(run: Run | null): BuiltGraph {
  const nodes = run?.nodes ?? [];
  const used = new Set<number>();
  const fb = run ? fallbackStatus(run) : 'pending';

  const slots: GraphNodeView[] = PIPELINE.map((def) => {
    let bestIdx = -1;
    let bestScore = 0;
    nodes.forEach((node, i) => {
      if (used.has(i)) return;
      const score = matches(def, node);
      if (score > bestScore) {
        bestScore = score;
        bestIdx = i;
      }
    });
    if (bestIdx >= 0 && bestScore >= 50) {
      used.add(bestIdx);
      const node = nodes[bestIdx];
      return {
        def,
        runNode: node,
        status: canonicalStatus(node.status) || fb,
        label: nodeLabel(node, def.label),
      };
    }
    return { def, status: fb, label: def.label };
  });

  const extras: GraphExtra[] = nodes
    .map((node, i) => ({ node, i }))
    .filter(({ i }) => !used.has(i))
    .map(({ node }) => ({
      runNode: node,
      status: canonicalStatus(node.status) || fb,
      label: nodeLabel(node, node.id),
    }));

  return { slots, extras };
}

/** Downstream stages (pipeline order) — i.e. what a re-run marks stale. */
export function downstreamOf(defId: string): NodeDef[] {
  const idx = PIPELINE.findIndex((d) => d.id === defId);
  if (idx < 0) return [];
  return PIPELINE.slice(idx + 1);
}

/** First stage that still needs attention — used to focus the viewport. */
export function focusNodeId(graph: BuiltGraph): string | null {
  const priority = ['failed', 'needs_review', 'running', 'stale', 'pending'];
  for (const status of priority) {
    const hit = graph.slots.find((s) => s.status === status);
    if (hit) return hit.def.id;
  }
  return graph.slots.length ? graph.slots[0].def.id : null;
}

export const SOCKET_COLORS: Record<string, string> = {
  mesh: '#4fd1c5',
  image: '#f472b6',
  direction: '#7c9cff',
  plan: '#b78bff',
  style: '#ff8fd1',
  views: '#ffd166',
  registration: '#6ee7b7',
  glb: '#59c2ff',
  maps: '#ffa94d',
  package: '#94a3b8',
  link: '#34d399',
  data: '#8b93a7',
};

export function socketColor(type: string): string {
  return SOCKET_COLORS[norm(type)] ?? SOCKET_COLORS.data;
}

export { NODE_W, COL_W, ROW1_Y, ROW2_Y };
