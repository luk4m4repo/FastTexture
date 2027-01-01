// Shared data shapes for the FastTexture backend contract.
// All fields are treated as optional/loose: the backend may vary slightly.

export type NodeStatus =
  | 'pending'
  | 'running'
  | 'needs_review'
  | 'failed'
  | 'stale'
  | 'locked'
  | 'done'
  | string;

export interface SocketRef {
  name: string;
  type: string;
}

export interface NodeArtifact {
  label: string;
  path: string;
}

export interface RunNode {
  id: string;
  label?: string;
  type?: string;
  status?: NodeStatus;
  inputs?: Array<string | SocketRef>;
  outputs?: Array<string | SocketRef>;
  params?: Record<string, unknown>;
  artifacts?: unknown;
  error?: string;
  provider?: string;
  cost?: number | string;
  [key: string]: unknown;
}

export interface RunView {
  id: string;
  name?: string;
  status?: string;
  clay_path?: string;
  generated_path?: string;
  prompt?: string;
  registration?: unknown;
  confidence?: number | string;
  locked?: boolean;
  note?: string;
  /** Optional job-specific reference list (manual web jobs). */
  references?: string[];
  /** View id to pass to import_web; empty for style-sheet jobs. */
  import_id?: string;
  [key: string]: unknown;
}

export interface BakeVersion {
  id?: string;
  name?: string;
  version?: string;
  label?: string;
  glb_path?: string;
  glb?: string;
  path?: string;
  created_at?: string;
  [key: string]: unknown;
}

export interface GalleryItem {
  id: string;
  image: string;
  category: string;
  view: string;
  version: number | null;
  map: string;
  stage?: string;
  label: string;
  prompt: string;
  refs: string[];
  provider?: string;
  provenance?: Record<string, unknown>;
  registration?: Record<string, unknown> | null;
  status?: string | null;
  active?: boolean;
  current?: boolean;
  overlay?: string | null;
  created_at?: string;
}

export interface LogEntryLike {
  ts?: string;
  time?: string;
  timestamp?: string;
  level?: string;
  msg?: string;
  message?: string;
  node?: string;
  [key: string]: unknown;
}

export interface Run {
  id: string;
  name?: string;
  status?: string;
  provider?: string;
  art_direction?: string;
  references?: string[];
  nodes?: RunNode[];
  views?: RunView[];
  views_count?: number;
  bake_versions?: BakeVersion[];
  latest_preview_glb?: string;
  atlas?: Record<string, string>;
  coverage?: unknown;
  logs?: unknown[];
  web_jobs?: unknown[];
  next_action?: string;
  created_at?: string;
  updated_at?: string;
  seed?: number | string;
  budget?: number | {
    max_paid_calls?: number;
    paid_calls?: number;
    cost_usd?: number;
    max_cost_usd?: number;
    [key: string]: unknown;
  };
  active_action?: string | null;
  active_action_started_at?: number | null;
  active_action_events_after?: number | null;
  mesh_path?: string;
  manifest?: unknown;
  settings?: {
    view_names?: string[];
    views?: number;
    pbr_maps?: string[];
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

export type ProvidersStatus = Record<string, unknown>;

export interface ProviderInfo {
  id: string;
  label: string;
  kind: string;
  env_key?: string;
  key_field?: string;
  key_configured?: boolean;
  available: boolean;
  model?: string;
  default_model?: string;
  base_url?: string;
  max_refs?: number;
  paid?: boolean;
  notes?: string;
  privacy_note?: string;
  custom?: boolean;
}

export interface ProviderKeyField {
  field: string;
  env_key: string;
  labels: string[];
  configured: boolean;
}

export interface ProvidersCatalogData {
  image: ProviderInfo[];
  pbr: Array<{ id: string; label: string; paid?: boolean }>;
  key_fields: ProviderKeyField[];
}

export interface AppSettingsData {
  workspace: string;
  default_workspace?: string;
  config_home?: string;
  workspace_source?: string;
  workspace_locked?: boolean;
  workspace_config_file?: string;
  env_file: string;
  blender_path: string;
  blender_available: boolean;
  keys_configured: {
    opencode: boolean;
    gemini: boolean;
    fal: boolean;
    openai?: boolean;
    openrouter?: boolean;
    custom?: boolean;
    [key: string]: boolean | undefined;
  };
  key_fields?: ProviderKeyField[];
  custom_provider?: {
    base_url: string;
    model: string;
    mode: string;
  };
  restart_supported: boolean;
  updated?: string[];
}

export interface HealthInfo {
  status?: string;
  version?: string;
  service?: string;
  instance_id?: string;
  [key: string]: unknown;
}

export interface Toast {
  id: number;
  kind: 'success' | 'error' | 'info';
  message: string;
}

export interface UploadDescriptor {
  path?: string;
  relative_path?: string;
  file_path?: string;
  filename?: string;
  name?: string;
  url?: string;
  [key: string]: unknown;
}
