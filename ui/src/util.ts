import type {
  NodeArtifact,
  Run,
  RunNode,
  SocketRef,
  UploadDescriptor,
} from './types';

/* ------------------------------------------------------------------ */
/* string helpers                                                      */
/* ------------------------------------------------------------------ */

export function norm(value: unknown): string {
  return String(value ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '');
}

export function titleize(value: unknown): string {
  const s = String(value ?? '').replace(/[_-]+/g, ' ').trim();
  if (!s) return '';
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function asArray<T>(value: unknown): T[] {
  if (Array.isArray(value)) return value as T[];
  if (value == null) return [];
  if (typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    for (const key of ['items', 'results', 'files', 'data', 'jobs', 'list']) {
      if (Array.isArray(obj[key])) return obj[key] as T[];
    }
  }
  return [];
}

export function pickString(obj: unknown, keys: string[]): string | undefined {
  if (!obj || typeof obj !== 'object') return undefined;
  const rec = obj as Record<string, unknown>;
  for (const key of keys) {
    const v = rec[key];
    if (typeof v === 'string' && v.length > 0) return v;
  }
  return undefined;
}

/* ------------------------------------------------------------------ */
/* formatting                                                          */
/* ------------------------------------------------------------------ */

export function fmtCost(value: unknown): string | null {
  const n =
    typeof value === 'number' ? value : parseFloat(String(value ?? ''));
  if (!isFinite(n)) return null;
  if (n === 0) return 'free';
  if (n < 0.01) return `$${n.toFixed(4)}`;
  if (n < 1000) return `$${n.toFixed(2)}`;
  return `$${n.toFixed(0)}`;
}

export function totalCost(run: Run | null | undefined): number | null {
  if (!run) return null;
  let sum = 0;
  let any = false;
  for (const node of run.nodes ?? []) {
    const n =
      typeof node.cost === 'number'
        ? node.cost
        : parseFloat(String(node.cost ?? ''));
    if (isFinite(n)) {
      sum += n;
      any = true;
    }
  }
  const budget =
    typeof run.budget === 'number' ? run.budget : parseFloat(String(run.budget ?? ''));
  if (isFinite(budget) && budget > 0) return budget;
  return any ? sum : null;
}

/** Short, state-aware label for the primary Next button (top bar + sidebar). */
export function nextStepLabel(run: Run | null | undefined): string {
  if (!run) return 'Next';
  const state = String(run.status ?? '').toLowerCase();
  const stale = Array.isArray(run.stale_nodes) ? (run.stale_nodes as unknown[]).map(String) : [];
  if (stale.includes('style_draft')) return 'Next — Regenerate look sheet';
  const views = run.views ?? [];
  const pending = views.filter((v) =>
    ['pending', 'stale', 'failed', 'generating'].includes(String(v.status ?? '').toLowerCase()),
  ).length;
  const accepted = views.filter((v) => String(v.status ?? '').toLowerCase() === 'accepted').length;
  switch (state) {
    case 'intake':
      return 'Next — Validate mesh';
    case 'prepare':
      return 'Next — Prepare geometry';
    case 'style_draft':
      return run.style_sheet
        ? `Next — Generate ${views.length} views`
        : 'Next — Generate look sheet';
    case 'needs_review':
      return 'Next — Approve look';
    case 'views':
      return pending > 0
        ? `Next — Generate ${pending} view${pending === 1 ? '' : 's'}`
        : `Next — Albedo preview (${accepted})`;
    case 'albedo_review':
      return 'Next — Compute PBR maps';
    case 'pbr':
      return 'Next — Compute PBR';
    case 'pbr_review': {
      const pendingPbr = views.filter(
        (v) => String(v.status ?? '').toLowerCase() === 'accepted' && v.pbr && !(v.pbr as Record<string, unknown>).accepted,
      ).length;
      return pendingPbr > 0 ? `Next — Review PBR (${pendingPbr})` : 'Next — Bake textures';
    }
    case 'bake':
      return 'Next — Bake textures';
    case 'coverage':
      return 'Next — Check coverage';
    case 'package':
      return 'Next — Package outputs';
    case 'share':
      return 'Next — Export share';
    case 'done':
      return 'Done';
    default:
      return 'Next';
  }
}

export function fmtTime(value: unknown): string {
  if (value == null || value === '') return '—';
  const d = new Date(String(value));
  if (isNaN(d.getTime())) return String(value);
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function fmtDuration(value: unknown): string {
  const n = typeof value === 'number' ? value : parseFloat(String(value ?? ''));
  if (!isFinite(n)) return '';
  if (n < 60) return `${n.toFixed(n < 10 ? 1 : 0)}s`;
  const m = n / 60;
  if (m < 60) return `${m.toFixed(m < 10 ? 1 : 0)}m`;
  return `${(m / 60).toFixed(1)}h`;
}

export function fmtPercent(value: unknown): string | null {
  let n = typeof value === 'number' ? value : parseFloat(String(value ?? ''));
  if (!isFinite(n)) return null;
  if (n > 0 && n <= 1) n = n * 100;
  return `${n.toFixed(n < 10 ? 1 : 0)}%`;
}

/* ------------------------------------------------------------------ */
/* status                                                              */
/* ------------------------------------------------------------------ */

const STATUS_ALIASES: Record<string, string> = {
  queued: 'pending',
  waiting: 'pending',
  idle: 'pending',
  notstarted: 'pending',
  todo: 'pending',
  inprogress: 'running',
  processing: 'running',
  active: 'running',
  working: 'running',
  review: 'needs_review',
  needreview: 'needs_review',
  awaitingreview: 'needs_review',
  approve: 'needs_review',
  error: 'failed',
  failure: 'failed',
  errored: 'failed',
  cancelled: 'failed',
  complete: 'done',
  completed: 'done',
  finished: 'done',
  success: 'done',
  ok: 'done',
  approved: 'done',
  accepted: 'done',
  outdated: 'stale',
  dirty: 'stale',
};

export function canonicalStatus(raw: unknown): string {
  const n = norm(raw);
  if (!n) return 'pending';
  if (STATUS_ALIASES[n]) return STATUS_ALIASES[n];
  for (const [key, val] of Object.entries(STATUS_ALIASES)) {
    if (n.startsWith(key)) return val;
  }
  const known = [
    'pending',
    'running',
    'needs_review',
    'failed',
    'stale',
    'locked',
    'done',
  ];
  if (known.includes(n)) return n;
  return String(raw);
}

export function statusLabel(raw: unknown): string {
  const c = canonicalStatus(raw);
  if (c === 'needs_review') return 'Needs review';
  return titleize(c);
}

export function isLiveStatus(raw: unknown): boolean {
  const c = canonicalStatus(raw);
  return (
    c === 'running' ||
    c === 'pending' ||
    c === 'needs_review'
  );
}

/* ------------------------------------------------------------------ */
/* node normalization                                                  */
/* ------------------------------------------------------------------ */

export function normalizeSockets(value: unknown): SocketRef[] {
  if (!Array.isArray(value)) return [];
  return value.map((entry, i) => {
    if (typeof entry === 'string') {
      return { name: entry, type: 'data' };
    }
    if (entry && typeof entry === 'object') {
      const rec = entry as Record<string, unknown>;
      const name =
        (typeof rec.name === 'string' && rec.name) ||
        (typeof rec.id === 'string' && rec.id) ||
        `port${i}`;
      const type =
        (typeof rec.type === 'string' && rec.type) ||
        (typeof rec.kind === 'string' && rec.kind) ||
        'data';
      return { name, type };
    }
    return { name: String(entry), type: 'data' };
  });
}

export function normalizeArtifacts(value: unknown): NodeArtifact[] {
  if (!value) return [];
  if (Array.isArray(value)) {
    return value
      .map((entry, i): NodeArtifact | null => {
        if (typeof entry === 'string') return { label: `file ${i + 1}`, path: entry };
        if (entry && typeof entry === 'object') {
          const rec = entry as Record<string, unknown>;
          const path = pickString(rec, [
            'path',
            'relative_path',
            'file_path',
            'url',
            'filename',
            'name',
          ]);
          if (!path) return null;
          const label =
            (typeof rec.name === 'string' && rec.name) ||
            (typeof rec.label === 'string' && rec.label) ||
            (typeof rec.kind === 'string' && rec.kind) ||
            path.split(/[\\/]/).pop() ||
            'artifact';
          return { label, path };
        }
        return null;
      })
      .filter((x): x is NodeArtifact => x !== null);
  }
  if (typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([label, path]) =>
        typeof path === 'string' ? { label, path } : null,
      )
      .filter((x): x is NodeArtifact => x !== null);
  }
  if (typeof value === 'string') return [{ label: 'artifact', path: value }];
  return [];
}

export function nodeLabel(node: RunNode | undefined, fallback: string): string {
  if (!node) return fallback;
  return (
    (typeof node.label === 'string' && node.label) ||
    (typeof node.type === 'string' && titleize(node.type)) ||
    titleize(node.id) ||
    fallback
  );
}

/* ------------------------------------------------------------------ */
/* uploads                                                             */
/* ------------------------------------------------------------------ */

export function pickUploadPaths(response: unknown): {
  all: string[];
  mesh?: string;
  refs: string[];
} {
  const rec = (response ?? {}) as Record<string, unknown>;
  const directMesh = pickString(rec, ['mesh_path', 'mesh', 'mesh_file']);
  const directRefs = Array.isArray(rec.reference_paths)
    ? (rec.reference_paths as unknown[]).filter(
        (x): x is string => typeof x === 'string',
      )
    : Array.isArray(rec.references)
      ? (rec.references as unknown[]).filter(
          (x): x is string => typeof x === 'string',
        )
      : [];

  const list: UploadDescriptor[] = Array.isArray(response)
    ? (response as UploadDescriptor[])
    : ([
        ...asArray<UploadDescriptor>(rec.files),
        ...asArray<UploadDescriptor>(rec.uploads),
        ...asArray<UploadDescriptor>(rec.items),
        ...asArray<UploadDescriptor>(rec.results),
        ...asArray<UploadDescriptor>(rec),
      ] as UploadDescriptor[]);

  const all = list
    .map((d) =>
      typeof d === 'string'
        ? d
        : pickString(d, [
            'path',
            'relative_path',
            'file_path',
            'url',
            'filename',
            'name',
          ]),
    )
    .filter((x): x is string => typeof x === 'string' && x.length > 0);

  // De-duplicate while keeping order (mesh is sent first).
  const seen = new Set<string>();
  const unique = all.filter((p) => (seen.has(p) ? false : (seen.add(p), true)));

  const mesh = directMesh ?? unique[0];
  const refs =
    directRefs.length > 0
      ? directRefs
      : unique.filter((p) => p !== mesh);

  return { all: unique, mesh, refs };
}

/* ------------------------------------------------------------------ */
/* misc                                                                */
/* ------------------------------------------------------------------ */

export function shortId(id: unknown): string {
  const s = String(id ?? '');
  return s.length > 10 ? `${s.slice(0, 8)}…` : s;
}

export function clip(text: unknown, max = 140): string {
  const s = String(text ?? '').trim();
  if (!s) return '';
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to legacy path */
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}
