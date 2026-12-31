import { useEffect, useState } from 'react';
import ActionButton from '../components/ActionButton';
import EmptyState from '../components/EmptyState';
import StatusBadge from '../components/StatusBadge';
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

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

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
            Provider status, bake defaults and workspace health — read-only where it matters.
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
              Read-only. Credential-looking keys are redacted before display; this UI never
              asks for provider secrets.
            </p>
          </>
        ) : (
          !metaError && <p className="muted">Waiting for /api/health…</p>
        )}
      </section>
    </div>
  );
}
