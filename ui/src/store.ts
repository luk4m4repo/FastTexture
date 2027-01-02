import { create } from 'zustand';
import { api, normalizeProviders, normalizeRuns } from './api';
import type {
  HealthInfo,
  LogEntryLike,
  ProviderInfo,
  ProvidersStatus,
  Run,
  Toast,
} from './types';
import { canonicalStatus } from './util';

interface AppState {
  // meta
  providers: ProvidersStatus | null;
  providerFlags: Record<string, boolean>;
  providerCatalog: ProviderInfo[];
  health: HealthInfo | null;
  metaError: string | null;

  // runs list
  runs: Run[];
  runsLoading: boolean;
  runsError: string | null;

  // active run
  run: Run | null;
  runLoading: boolean;
  runError: string | null;

  // workbench selection
  selectedNodeId: string | null;
  selectedViewId: string | null;
  selectedMap: string | null;
  previewTab: string;
  /** bake version focused from the left-hand history rail */
  focusVersion: string | null;

  // toasts
  toasts: Toast[];

  // live action + streamed log entries while an action is running
  actionBusy: string | null;
  liveEvents: LogEntryLike[];

  loadMeta: () => Promise<void>;
  loadRuns: () => Promise<void>;
  loadRun: (id: string) => Promise<void>;
  refreshRun: () => Promise<void>;
  clearRun: () => void;

  selectNode: (id: string | null) => void;
  selectView: (id: string | null) => void;
  selectMap: (name: string | null) => void;
  setPreviewTab: (tab: string) => void;
  setFocusVersion: (v: string | null) => void;

  pushToast: (kind: Toast['kind'], message: string) => void;
  dismissToast: (id: number) => void;

  runAction: (
    id: string,
    body: Record<string, unknown>,
    opts?: { successMessage?: string },
  ) => Promise<boolean>;
  saveArtDirection: (id: string, text: string) => Promise<boolean>;
  saveSettings: (
    id: string,
    body: Record<string, unknown>,
  ) => Promise<boolean>;
}

let toastSeq = 0;

export const useStore = create<AppState>((set, get) => ({
  providers: null,
  providerFlags: {},
  providerCatalog: [],
  health: null,
  metaError: null,

  runs: [],
  runsLoading: false,
  runsError: null,

  run: null,
  runLoading: false,
  runError: null,

  selectedNodeId: null,
  selectedViewId: null,
  selectedMap: null,
  previewTab: 'nodegraph',
  focusVersion: null,

  toasts: [],

  actionBusy: null,
  liveEvents: [],

  loadMeta: async () => {
    const [providersRes, catalogRes, healthRes] = await Promise.allSettled([
      api.providers(),
      api.providerCatalog(),
      api.health(),
    ]);
    const patch: Partial<AppState> = {};
    if (providersRes.status === 'fulfilled') {
      patch.providers = providersRes.value;
      patch.providerFlags = normalizeProviders(providersRes.value);
    }
    if (catalogRes.status === 'fulfilled') {
      patch.providerCatalog = catalogRes.value.image ?? [];
    }
    if (healthRes.status === 'fulfilled') {
      patch.health = healthRes.value;
    }
    if (providersRes.status === 'rejected' || healthRes.status === 'rejected') {
      const first =
        providersRes.status === 'rejected'
          ? providersRes.reason
          : healthRes.status === 'rejected'
            ? healthRes.reason
            : null;
      patch.metaError = first instanceof Error ? first.message : String(first ?? '');
    }
    set(patch);
  },

  loadRuns: async () => {
    set({ runsLoading: true, runsError: null });
    try {
      const payload = await api.runs();
      set({ runs: normalizeRuns(payload), runsLoading: false });
    } catch (err) {
      set({
        runsLoading: false,
        runsError: err instanceof Error ? err.message : String(err),
      });
    }
  },

  loadRun: async (id: string) => {
    set({ runLoading: true, runError: null });
    try {
      const run = await api.run(id);
      set({
        run,
        runLoading: false,
        selectedNodeId: null,
        selectedViewId: null,
        selectedMap: null,
      });
    } catch (err) {
      set({
        runLoading: false,
        runError: err instanceof Error ? err.message : String(err),
      });
    }
  },

  refreshRun: async () => {
    const current = get().run;
    if (!current) return;
    try {
      const run = await api.run(current.id);
      set({ run, runError: null });
    } catch (err) {
      // Keep showing stale data but surface the problem.
      set({ runError: err instanceof Error ? err.message : String(err) });
    }
  },

  clearRun: () =>
    set({
      run: null,
      runError: null,
      selectedNodeId: null,
      selectedViewId: null,
      selectedMap: null,
    }),

  selectNode: (id) => set({ selectedNodeId: id }),
  selectView: (id) => set({ selectedViewId: id }),
  selectMap: (name) => set({ selectedMap: name }),
  setPreviewTab: (tab) => set({ previewTab: tab }),
  setFocusVersion: (v) => set({ focusVersion: v }),

  pushToast: (kind, message) => {
    const id = ++toastSeq;
    set({ toasts: [...get().toasts, { id, kind, message }] });
    const ttl = kind === 'error' ? 9000 : 4500;
    window.setTimeout(() => get().dismissToast(id), ttl);
  },

  dismissToast: (id) =>
    set({ toasts: get().toasts.filter((t) => t.id !== id) }),

  runAction: async (id, body, opts) => {
    const busyLabel = body.view
      ? `${String(body.action)} · ${String(body.view)}`
      : String(body.action);
    set({ actionBusy: busyLabel, liveEvents: [] });
    try {
      await api.action(id, body);
      if (opts?.successMessage) get().pushToast('success', opts.successMessage);
      await Promise.all([get().refreshRun(), get().loadRuns()]);
      return true;
    } catch (err) {
      get().pushToast(
        'error',
        `Action "${String(body.action)}" failed: ${
          err instanceof Error ? err.message : String(err)
        }`,
      );
      return false;
    } finally {
      set({ actionBusy: null, liveEvents: [] });
    }
  },

  saveArtDirection: async (id, text) => {
    try {
      await api.setArtDirection(id, text);
      get().pushToast('success', 'Art direction saved.');
      await get().refreshRun();
      return true;
    } catch (err) {
      get().pushToast(
        'error',
        `Could not save art direction: ${
          err instanceof Error ? err.message : String(err)
        }`,
      );
      return false;
    }
  },

  saveSettings: async (id, body) => {
    try {
      await api.settings(id, body);
      get().pushToast('success', 'Settings saved.');
      await get().refreshRun();
      return true;
    } catch (err) {
      get().pushToast(
        'error',
        `Could not save settings: ${
          err instanceof Error ? err.message : String(err)
        }`,
      );
      return false;
    }
  },
}));

/** True while a run should be auto-refreshed. */
export function shouldAutoRefresh(run: Run | null | undefined): boolean {
  if (!run) return false;
  const c = canonicalStatus(run.status);
  return c === 'running' || c === 'pending';
}
