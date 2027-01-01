import { useEffect, useState } from 'react';
import ActionButton from '../components/ActionButton';
import EmptyState from '../components/EmptyState';
import StatusBadge from '../components/StatusBadge';
import { api } from '../api';
import type { AppSettingsData } from '../types';
import { useStore } from '../store';

interface BakeDefaults {
  enabled: boolean;
  resolution: number;
  samples: number;
  format: string;
}

const BAKE_KEY = 'ft.bakeDefaults';

const DEFAULT_BAKE: BakeDefaults = {
  enabled: true,
  resolution: 2048,
  samples: 64,
  format: 'png',
};

function loadBake(): BakeDefaults {
  try {
    const raw = window.localStorage.getItem(BAKE_KEY);
    if (!raw) return DEFAULT_BAKE;
    return { ...DEFAULT_BAKE, ...(JSON.parse(raw) as Partial<BakeDefaults>) };
  } catch {
    return DEFAULT_BAKE;
  }
}

/** Redact anything that looks like a credential before display. */
function sanitize(value: unknown, key = ''): unknown {
  if (/key|token|secret|password|passwd|credential|auth|bearer/i.test(key)) {
    return value == null || value === '' ? value : '••• (redacted)';
  }
  if (Array.isArray(value)) return value.map((v, i) => sanitize(v, String(i)));
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = sanitize(v, k);
    }
    return out;
  }
  return value;
}

export default function Settings() {
  const providers = useStore((s) => s.providers);
  const providerFlags = useStore((s) => s.providerFlags);
  const health = useStore((s) => s.health);
  const metaError = useStore((s) => s.metaError);
  const loadMeta = useStore((s) => s.loadMeta);
  const run = useStore((s) => s.run);
  const runs = useStore((s) => s.runs);
  const saveSettings = useStore((s) => s.saveSettings);
  const pushToast = useStore((s) => s.pushToast);

  const [bake, setBake] = useState<BakeDefaults>(loadBake);
  const [applyBusy, setApplyBusy] = useState(false);

  const [appCfg, setAppCfg] = useState<AppSettingsData | null>(null);
  const [blenderPath, setBlenderPath] = useState('');
  const [keyValues, setKeyValues] = useState<Record<string, string>>({});
  const [customBaseUrl, setCustomBaseUrl] = useState('');
  const [customModel, setCustomModel] = useState('');
  const [customMode, setCustomMode] = useState('openai_images');
  const [workspacePath, setWorkspacePath] = useState('');
  const [migrateWorkspace, setMigrateWorkspace] = useState(true);
  const [savingWorkspace, setSavingWorkspace] = useState(false);
  const [workspaceInfo, setWorkspaceInfo] = useState('');
  const [savingCfg, setSavingCfg] = useState(false);
  const [cfgError, setCfgError] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);
  const [restartError, setRestartError] = useState<string | null>(null);

  async function loadConfig() {
    try {
      const cfg = await api.appSettings();
      setAppCfg(cfg);
      setBlenderPath(cfg.blender_path ?? '');
      setWorkspacePath(cfg.workspace ?? '');
      setCustomBaseUrl(cfg.custom_provider?.base_url ?? '');
      setCustomModel(cfg.custom_provider?.model ?? '');
      setCustomMode(cfg.custom_provider?.mode ?? 'openai_images');
      setCfgError(null);
    } catch (err) {
      setCfgError(err instanceof Error ? err.message : String(err));
    }
  }

  useEffect(() => {
    void loadMeta();
    void loadConfig();
  }, [loadMeta]);

  async function saveIntegrations() {
    setSavingCfg(true);
    setCfgError(null);
    try {
      const body: Record<string, unknown> = {
        blender_path: blenderPath,
        custom_base_url: customBaseUrl.trim(),
        custom_model: customModel.trim(),
        custom_mode: customMode,
      };
      for (const [field, value] of Object.entries(keyValues)) {
        if (value.trim()) body[field] = value.trim();
      }
      const cfg = await api.saveAppSettings(body);
      setAppCfg(cfg);
      setBlenderPath(cfg.blender_path ?? '');
      setCustomBaseUrl(cfg.custom_provider?.base_url ?? '');
      setCustomModel(cfg.custom_provider?.model ?? '');
      setCustomMode(cfg.custom_provider?.mode ?? 'openai_images');
      setKeyValues({});
      pushToast('success', 'Integration settings saved.');
      await loadMeta();
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setCfgError(message);
      pushToast('error', `Settings save failed: ${message}`);
    } finally {
      setSavingCfg(false);
    }
  }

  async function saveWorkspace(nextPath?: string) {
    const target = (nextPath ?? workspacePath).trim();
    if (!target) {
      pushToast('info', 'Enter an absolute folder path for the workspace.');
      return;
    }
    setSavingWorkspace(true);
    setWorkspaceInfo('');
    try {
      const res = (await api.saveAppSettings({
        workspace_dir: target,
        migrate_workspace: migrateWorkspace,
      })) as AppSettingsData & {
        workspace_changed?: {
          changed?: boolean;
          migrated?: boolean;
          copied?: Record<string, number>;
          previous?: string;
        };
      };
      setAppCfg(res);
      setWorkspacePath(res.workspace ?? target);
      const ch = res.workspace_changed;
      if (ch?.changed) {
        const copied = ch.copied ?? {};
        const parts = Object.entries(copied).map(([k, n]) => `${k} (${n} files)`);
        setWorkspaceInfo(
          `Workspace moved to ${res.workspace}` +
            (ch.migrated ? (parts.length ? ` — copied ${parts.join(', ')}.` : ' — copied existing data.') : ' — existing data was not copied.'),
        );
        pushToast('success', 'Workspace folder updated.');
        await Promise.all([useStore.getState().loadRuns(), loadMeta()]);
      } else {
        setWorkspaceInfo(`Workspace unchanged: ${res.workspace}`);
        pushToast('info', 'Workspace path already in use.');
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setWorkspaceInfo('');
      pushToast('error', `Workspace change failed: ${message}`);
    } finally {
      setSavingWorkspace(false);
    }
  }

  async function restartApp() {
    setRestarting(true);
    setRestartError(null);
    const oldId =
      health && typeof health.instance_id === 'string' ? health.instance_id : null;
    try {
      const res = await api.restart();
      pushToast('info', res.message || 'FastTexture is restarting…');
      const started = Date.now();
      await new Promise<void>((resolve, reject) => {
        const poll = async () => {
          try {
            const r = await fetch('/api/health', { cache: 'no-store' });
            if (r.ok) {
              const payload = (await r.json()) as { status?: string; instance_id?: string };
              const isNewInstance =
                payload.status === 'ok' &&
                (!oldId || !payload.instance_id || payload.instance_id !== oldId);
              if (isNewInstance && Date.now() - started > 700) {
                resolve();
                return;
              }
            }
          } catch {
            /* old server is down; keep waiting for the replacement */
          }
          if (Date.now() - started > 35000) {
            reject(new Error('Restart timed out after 35 seconds. Check the server log.'));
            return;
          }
          window.setTimeout(poll, 500);
        };
        window.setTimeout(poll, 900);
      });
      window.location.reload();
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setRestartError(message);
      setRestarting(false);
      pushToast('error', message);
    }
  }

  function persistBake(next: BakeDefaults) {
    setBake(next);
    try {
      window.localStorage.setItem(BAKE_KEY, JSON.stringify(next));
    } catch {
      /* storage unavailable */
    }
  }

  async function applyToRun() {
    const target = run ?? runs[0] ?? null;
    if (!target) {
      pushToast('info', 'Open a run first, then apply bake defaults.');
      return;
    }
    setApplyBusy(true);
    try {
      await saveSettings(target.id, { bake: bake });
    } finally {
      setApplyBusy(false);
    }
  }

  const flagEntries = Object.entries(providerFlags);
  const sanitizedHealth = health ? sanitize(health) : null;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p className="page-sub">
            Provider status, local integrations, restart, bake defaults and workspace health.
          </p>
        </div>
        <div className="page-actions">
          <ActionButton icon="⟳" onClick={() => void loadMeta()}>
            Re-check providers
          </ActionButton>
        </div>
      </div>

      {metaError && (
        <div className="banner error" role="alert">
          <span>Could not reach the backend: {metaError}</span>
          <ActionButton size="sm" onClick={() => void loadMeta()}>
            Retry
          </ActionButton>
        </div>
      )}

      {/* ---- providers ------------------------------------------- */}
      <section className="panel" aria-label="Providers">
        <div className="panel-head">
          <h2>Providers</h2>
          <span className="muted">Configuration flags only — secrets never leave the server.</span>
        </div>

        {flagEntries.length === 0 ? (
          <EmptyState
            compact
            icon="⚙"
            title="No provider status"
            hint="The backend did not report /api/providers/status."
          />
        ) : (
          <div className="provider-grid">
            {flagEntries.map(([name, configured]) => (
              <div key={name} className={`provider-card ${configured ? 'ok' : 'off'}`}>
                <div className="provider-name">{name}</div>
                <div className="provider-state">
                  <span className={`provider-dot ${configured ? 'ok' : 'off'}`} aria-hidden="true" />
                  {configured ? 'configured' : 'not configured'}
                </div>
                <p className="provider-note">
                  {configured
                    ? 'Ready to use for runs.'
                    : 'Runs that pick this provider will fall back or wait for keys on the server.'}
                </p>
              </div>
            ))}
          </div>
        )}

        {providers && (
          <p className="muted settings-footnote">
            Raw status object: keys only, values reduced to booleans above.
          </p>
        )}
      </section>

      {/* ---- integrations / local settings ----------------------- */}
      <section className="panel" aria-label="Integrations and local configuration">
        <div className="panel-head">
          <h2>Integrations &amp; local settings</h2>
          <span className="muted">
            Saved in your local workspace <code>.env</code>; keys are write-only.
          </span>
        </div>

        <div className="settings-form">
          <div className="field">
            <label className="field-label" htmlFor="cfg-blender">
              Blender executable — optional fallback converter (OBJ/FBX/GLB/GLTF/STL/USD import natively)
            </label>
            <input
              id="cfg-blender"
              className="input"
              value={blenderPath}
              onChange={(e) => setBlenderPath(e.target.value)}
              placeholder="C:\Program Files\Blender Foundation\Blender 5.0\blender.exe"
              disabled={savingCfg}
            />
            <span className="field-hint">
              {appCfg?.blender_available
                ? 'Blender executable found — available as an optional fallback converter.'
                : 'Optional: FBX/GLB/GLTF/STL/USD/OBJ load natively without Blender; set this only for exotic formats.'}
            </span>
          </div>

          {(appCfg?.key_fields ?? [
            { field: 'opencode_api_key', env_key: 'OPENCODE_API_KEY', labels: ['OpenCode'], configured: false },
            { field: 'gemini_api_key', env_key: 'GEMINI_API_KEY', labels: ['Gemini'], configured: false },
            { field: 'fal_api_key', env_key: 'FAL_KEY', labels: ['fal.ai'], configured: false },
          ]).map((kf) => {
            const multi = kf.labels.length > 1 ? ` (+${kf.labels.length - 1} more provider${kf.labels.length > 2 ? 's' : ''})` : '';
            return (
              <div className="field" key={kf.field}>
                <label className="field-label" htmlFor={`cfg-${kf.field}`}>
                  {kf.labels[0] ?? kf.field}
                  {multi} — API key <code>{kf.env_key}</code>
                </label>
                <input
                  id={`cfg-${kf.field}`}
                  className="input"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={keyValues[kf.field] ?? ''}
                  onChange={(e) =>
                    setKeyValues((cur) => ({ ...cur, [kf.field]: e.target.value }))
                  }
                  placeholder={
                    kf.configured
                      ? 'Configured — leave blank to keep current key'
                      : `Paste ${kf.env_key}`
                  }
                  disabled={savingCfg}
                />
              </div>
            );
          })}

          <div className="field">
            <label className="field-label" htmlFor="cfg-custom-base">
              Custom provider — base URL (OpenAI-compatible endpoint)
            </label>
            <input
              id="cfg-custom-base"
              className="input mono"
              value={customBaseUrl}
              onChange={(e) => setCustomBaseUrl(e.target.value)}
              placeholder="https://api.example.com/v1  (or http://localhost:20128/v1)"
              spellCheck={false}
              disabled={savingCfg}
            />
            <span className="field-hint">
              HTTPS required (plain http only for localhost proxies). Images are sent only to
              this endpoint; the key is the custom API key above.
            </span>
          </div>

          <div className="field-row">
            <div className="field">
              <label className="field-label" htmlFor="cfg-custom-model">
                Custom provider — model
              </label>
              <input
                id="cfg-custom-model"
                className="input mono"
                value={customModel}
                onChange={(e) => setCustomModel(e.target.value)}
                placeholder="vendor/image-model"
                spellCheck={false}
                disabled={savingCfg}
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="cfg-custom-mode">
                Custom provider — protocol
              </label>
              <select
                id="cfg-custom-mode"
                className="input"
                value={customMode}
                onChange={(e) => setCustomMode(e.target.value)}
                disabled={savingCfg}
              >
                <option value="openai_images">OpenAI Images edits (/images/edits)</option>
                <option value="openai_chat">Chat completions with image output</option>
              </select>
            </div>
          </div>
        </div>

        <div className="settings-actions">
          <ActionButton
            variant="primary"
            busy={savingCfg}
            onClick={() => void saveIntegrations()}
          >
            Save integration settings
          </ActionButton>
          <span className="muted">
            Keys are sent only to this local backend, stored in{' '}
            <code>{appCfg?.env_file ?? 'workspace .env'}</code>, and never returned to the
            browser.
          </span>
        </div>

        {cfgError && (
          <p className="form-error" role="alert">
            {cfgError}
          </p>
        )}

        {appCfg && (
          <dl className="kv">
            <div className="kv-row">
              <dt>workspace</dt>
              <dd className="mono">{appCfg.workspace}</dd>
            </div>
            <div className="kv-row">
              <dt>settings file</dt>
              <dd className="mono">{appCfg.env_file}</dd>
            </div>
          </dl>
        )}
      </section>

      {/* ---- workspace folder ------------------------------------- */}
      <section className="panel" aria-label="Workspace folder">
        <div className="panel-head">
          <h2>Workspace folder</h2>
          <span className="muted">
            Where runs, uploads and inbox are stored. App config/keys stay in{' '}
            <code>{appCfg?.config_home ?? '~/.fasttexture'}</code>.
          </span>
        </div>
        <div className="settings-form">
          <div className="field">
            <label className="field-label" htmlFor="cfg-workspace">
              FastTexture runs folder
            </label>
            <div className="field-row">
              <input
                id="cfg-workspace"
                className="input mono"
                value={workspacePath}
                onChange={(e) => setWorkspacePath(e.target.value)}
                placeholder={appCfg?.default_workspace ?? 'C:\\Users\\you\\.fasttexture'}
                disabled={savingWorkspace || Boolean(appCfg?.workspace_locked)}
                spellCheck={false}
              />
            </div>
            <span className="field-hint">
              Absolute path, e.g. <code>D:\FastTextureRuns</code>. Current source:{' '}
              {appCfg?.workspace_source === 'env'
                ? 'FASTTEXTURE_WORKSPACE environment variable (locked)'
                : appCfg?.workspace_source === 'config'
                  ? 'custom setting'
                  : 'default'}{' '}
              · default <code>{appCfg?.default_workspace ?? '—'}</code>
            </span>
          </div>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={migrateWorkspace}
              onChange={(e) => setMigrateWorkspace(e.target.checked)}
              disabled={savingWorkspace || Boolean(appCfg?.workspace_locked)}
            />
            <span>
              Copy existing <code>runs</code>, <code>uploads</code> and <code>inbox</code> to
              the new folder (recommended — existing files in the destination with the same
              names are overwritten; nothing is deleted from the old folder)
            </span>
          </label>
        </div>
        <div className="settings-actions">
          <ActionButton
            variant="primary"
            busy={savingWorkspace}
            disabled={Boolean(appCfg?.workspace_locked)}
            title={
              appCfg?.workspace_locked
                ? 'Unset FASTTEXTURE_WORKSPACE to change the workspace here.'
                : 'Validate the folder, copy data if requested and switch immediately.'
            }
            onClick={() => void saveWorkspace()}
          >
            Save workspace folder
          </ActionButton>
          <ActionButton
            variant="ghost"
            disabled={savingWorkspace || Boolean(appCfg?.workspace_locked) || !appCfg?.default_workspace}
            title="Switch back to the default folder (~/.fasttexture)"
            onClick={() => {
              const def = appCfg?.default_workspace ?? '';
              setWorkspacePath(def);
              void saveWorkspace(def);
            }}
          >
            Reset to default
          </ActionButton>
          <span className="muted">
            Applies immediately; no restart needed. Keys and Blender path are not moved.
          </span>
        </div>
        {workspaceInfo && (
          <p className="field-hint" role="status">
            {workspaceInfo}
          </p>
        )}
      </section>

      {/* ---- restart ---------------------------------------------- */}
      <section className="panel" aria-label="Restart FastTexture">
        <div className="panel-head">
          <h2>Restart FastTexture</h2>
          <span className="muted">
            {appCfg?.restart_supported
              ? 'Graceful relaunch on the same host and port'
              : 'Only available when launched with `fasttexture ui`'}
          </span>
        </div>
        <p className="muted">
          Restarts the local server and reloads environment settings. The page disconnects
          briefly and reconnects automatically when the new server is ready.
        </p>
        <div className="settings-actions">
          <ActionButton
            variant="secondary"
            busy={restarting}
            disabled={!appCfg?.restart_supported || restarting}
            onClick={() => void restartApp()}
          >
            ↻ Restart FastTexture
          </ActionButton>
          {restarting && <span className="muted">Restarting… reconnecting automatically.</span>}
        </div>
        {restartError && (
          <p className="form-error" role="alert">
            {restartError}
          </p>
        )}
      </section>

      {/* ---- bake defaults ---------------------------------------- */}
      <section className="panel" aria-label="Bake defaults">
        <div className="panel-head">
          <h2>Bake defaults</h2>
          <span className="muted">Stored in this browser; applied per run on request.</span>
        </div>

        <div className="settings-form">
          <div className="field">
            <label className="checkbox">
              <input
                type="checkbox"
                checked={bake.enabled}
                onChange={(e) => persistBake({ ...bake, enabled: e.target.checked })}
              />
              <span>Enable surface bake by default</span>
            </label>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="bake-res">Resolution</label>
            <select
              id="bake-res"
              className="input"
              value={bake.resolution}
              onChange={(e) => persistBake({ ...bake, resolution: Number(e.target.value) })}
            >
              {[1024, 2048, 4096, 8192].map((r) => (
                <option key={r} value={r}>
                  {r} × {r}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="bake-samples">Samples</label>
            <input
              id="bake-samples"
              className="input"
              type="number"
              min={1}
              max={4096}
              value={bake.samples}
              onChange={(e) => persistBake({ ...bake, samples: Number(e.target.value) })}
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="bake-format">Format</label>
            <select
              id="bake-format"
              className="input"
              value={bake.format}
              onChange={(e) => persistBake({ ...bake, format: e.target.value })}
            >
              <option value="png">PNG (lossless)</option>
              <option value="jpg">JPEG (smaller)</option>
              <option value="webp">WebP</option>
            </select>
          </div>
        </div>

        <div className="settings-actions">
          <ActionButton
            variant="primary"
            busy={applyBusy}
            onClick={() => void applyToRun()}
            title={`POST /api/runs/${run?.id ?? '{id}'}/settings with {bake: …}`}
          >
            Apply to current run
          </ActionButton>
          <span className="muted">
            {run
              ? `Target: ${run.name || run.id}`
              : runs.length > 0
                ? `No run open — will target the most recent run.`
                : 'Open a run to apply these defaults.'}
          </span>
        </div>
      </section>

      {/* ---- workspace / health ----------------------------------- */}
      <section className="panel" aria-label="Workspace health">
        <div className="panel-head">
          <h2>Workspace & health</h2>
          <div className="panel-head-right">
            {health ? (
              <StatusBadge status="done" title="Backend health endpoint reachable" />
            ) : (
              <StatusBadge status="failed" title="Health endpoint unreachable" />
            )}
          </div>
        </div>

        <dl className="kv">
          <div className="kv-row">
            <dt>API base</dt>
            <dd className="mono">{window.location.origin}</dd>
          </div>
          <div className="kv-row">
            <dt>share mode</dt>
            <dd>{window.__FASTTEXTURE_SHARE__ ? 'static report' : 'interactive app'}</dd>
          </div>
          <div className="kv-row">
            <dt>open runs</dt>
            <dd>{runs.length}</dd>
          </div>
        </dl>

        {sanitizedHealth ? (
          <>
            <span className="port-label">GET /api/health</span>
            <pre className="json-block" aria-label="Backend health JSON">
              {JSON.stringify(sanitizedHealth, null, 2)}
            </pre>
            <p className="muted">
              Read-only health payload. Credential-looking values are redacted before display;
              API keys can be updated only through the write-only integration fields above.
            </p>
          </>
        ) : (
          !metaError && <p className="muted">Waiting for /api/health…</p>
        )}
      </section>
    </div>
  );
}
