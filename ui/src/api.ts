// Thin API client for the FastTexture backend contract.
// In static share mode all /api calls are disabled and assets resolve
// through relative URLs instead.

import type {
  AppSettingsData,
  GalleryItem,
  HealthInfo,
  ProviderInfo,
  ProvidersCatalogData,
  ProvidersStatus,
  Run,
  UploadDescriptor,
} from './types';
import { pickUploadPaths } from './util';

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export function isShareMode(): boolean {
  return window.__FASTTEXTURE_SHARE__ === true;
}

/** Base directory for relative share assets (set by the share loader). */
let shareBase = '';
export function setShareBase(base: string): void {
  shareBase = base;
}
export function getShareBase(): string {
  return shareBase;
}

function isAbsolute(path: string): boolean {
  return /^(https?:|data:|blob:|\/\/)/i.test(path);
}

/**
 * Resolve an artifact to a usable URL.
 * - normal mode: /api/artifacts/<run_id>/<relative path>
 * - share mode:  relative path from share_data.json, as-is
 *
 * Pass a version (e.g. run.updated_at) for mutable artifacts (GLB / preview
 * images) so a regenerated file gets a fresh URL and never hits a stale
 * in-session browser cache.
 */
export function artifactUrl(runId: string | undefined, path: string, version?: string | number | null): string {
  if (!path) return '';
  if (isAbsolute(path)) return path;
  const rel = path.replace(/^[\\/]+/g, '').replace(/\\/g, '/');
  const q = version != null && String(version) ? `?v=${encodeURIComponent(String(version))}` : '';
  if (isShareMode()) return `${shareBase}${rel}${q}`;
  if (rel.startsWith('api/')) return `/${rel}${q}`;
  if (!runId) return `${rel}${q}`;
  return `/api/artifacts/${encodeURIComponent(runId)}/${rel
    .split('/')
    .map(encodeURIComponent)
    .join('/')}${q}`;
}

/** Resolve a plain asset (GLB etc.) — same rules as artifactUrl. */
export function assetUrl(runId: string | undefined, path: string | undefined,
                         version?: string | number | null): string {
  if (!path) return '';
  return artifactUrl(runId, path, version);
}

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, options);
  } catch (err) {
    throw new ApiError(
      `Cannot reach backend at ${path} (${String(err)})`,
      0,
    );
  }
  if (!res.ok) {
    let detail = '';
    try {
      const text = await res.text();
      detail = text.slice(0, 400);
    } catch {
      /* ignore */
    }
    throw new ApiError(
      detail
        ? `${res.status} ${res.statusText}: ${detail}`
        : `${res.status} ${res.statusText}`,
      res.status,
    );
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    return text as unknown as T;
  }
}

function json(body: unknown): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
}

function put(body: unknown): RequestInit {
  return {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
}

export interface UploadResult {
  mesh?: string;
  refs: string[];
  all: string[];
}

export const api = {
  health: () => request<HealthInfo>('/api/health'),

  providers: () => request<ProvidersStatus>('/api/providers/status'),

  providerCatalog: () => request<ProvidersCatalogData>('/api/providers/catalog'),

  appSettings: () => request<AppSettingsData>('/api/settings'),

  saveAppSettings: (body: Record<string, unknown>) =>
    request<AppSettingsData>('/api/settings', put(body)),

  restart: () =>
    request<{ restarting: boolean; message: string }>('/api/admin/restart', {
      method: 'POST',
    }),

  runs: () => request<unknown>('/api/runs'),

  run: (id: string) => request<Run>(`/api/runs/${encodeURIComponent(id)}`),

  upload: async (files: File[]): Promise<UploadResult> => {
    const fd = new FormData();
    // Mesh first: the contract's generic endpoint returns descriptors in order.
    for (const file of files) fd.append('files', file, file.name);
    const res = await request<unknown>('/api/uploads', {
      method: 'POST',
      body: fd,
    });
    return pickUploadPaths(res);
  },

  createRun: (body: Record<string, unknown>) =>
    request<Run>('/api/runs', json(body)),

  setArtDirection: (id: string, text: string) =>
    request<unknown>(
      `/api/runs/${encodeURIComponent(id)}/art_direction`,
      put({ text }),
    ),

  settings: (id: string, body: Record<string, unknown>) =>
    request<unknown>(
      `/api/runs/${encodeURIComponent(id)}/settings`,
      json(body),
    ),

  action: (id: string, body: Record<string, unknown>) =>
    request<unknown>(
      `/api/runs/${encodeURIComponent(id)}/action`,
      json(body),
    ),

  webJobs: (id: string) =>
    request<unknown>(`/api/runs/${encodeURIComponent(id)}/web_jobs`),

  gallery: (id: string) =>
    request<{ items: GalleryItem[]; count: number }>(
      `/api/runs/${encodeURIComponent(id)}/gallery`,
    ),

  deleteRun: (id: string) =>
    request<{ deleted: string }>(`/api/runs/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  replaceMesh: async (id: string, file: File): Promise<Run> => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    return request<Run>(`/api/runs/${encodeURIComponent(id)}/mesh`, {
      method: 'POST',
      body: fd,
    });
  },

  /**
   * Open the SSE progress stream. Returns null when the browser cannot
   * subscribe (callers fall back to polling).
   */
  events(id: string, onMessage: (data: string) => void, after = 0): EventSource | null {
    if (isShareMode() || typeof EventSource === 'undefined') return null;
    try {
      const q = after > 0 ? `?after=${encodeURIComponent(String(after))}` : '';
      const source = new EventSource(
        `/api/runs/${encodeURIComponent(id)}/events${q}`,
      );
      source.onmessage = (ev) => onMessage(ev.data);
      source.onerror = () => {
        /* polling covers us; the browser will retry on its own */
      };
      return source;
    } catch {
      return null;
    }
  },
};

/** Normalize GET /api/runs into a plain array of runs. */
export function normalizeRuns(payload: unknown): Run[] {
  if (Array.isArray(payload)) return payload as Run[];
  if (payload && typeof payload === 'object') {
    const rec = payload as Record<string, unknown>;
    for (const key of ['runs', 'items', 'results', 'data']) {
      if (Array.isArray(rec[key])) return rec[key] as Run[];
    }
    // Single run object
    if (typeof rec.id === 'string') return [payload as Run];
  }
  return [];
}

/** Normalize GET /api/providers/status into boolean flags (image + PBR). */
export function normalizeProviders(
  payload: unknown,
): Record<string, boolean> {
  const out: Record<string, boolean> = {};
  if (!payload || typeof payload !== 'object') return out;
  const visit = (rec: Record<string, unknown>): void => {
    for (const [key, value] of Object.entries(rec)) {
      if (key === 'env') continue; // credential presence is shown in raw status
      if (typeof value === 'boolean') {
        out[key] = value;
      } else if (value && typeof value === 'object') {
        const sub = value as Record<string, unknown>;
        const flag =
          sub.configured ?? sub.ok ?? sub.enabled ?? sub.available ?? sub.ready;
        if (typeof flag === 'boolean') out[key] = flag;
        else visit(sub);
      } else if (typeof value === 'string') {
        out[key] = value.length > 0 && value !== '0';
      }
    }
  };
  visit(payload as Record<string, unknown>);
  return out;
}

export type { UploadDescriptor };
