import { useEffect, useMemo, useState } from 'react';
import ArtifactImage from '../components/ArtifactImage';
import AtlasGrid, { atlasEntries } from '../components/AtlasGrid';
import EmptyState from '../components/EmptyState';
import LogList from '../components/LogList';
import ModelViewer from '../components/ModelViewer';
import StatusBadge from '../components/StatusBadge';
import { artifactUrl, setShareBase } from '../api';
import type { Run } from '../types';
import { fmtCost, fmtPercent, fmtTime, totalCost } from '../util';

interface ShareData {
  run?: Run;
  manifest?: unknown;
  coverage?: unknown;
  base?: string;
  assets_base?: string;
  share_base?: string;
  generated_at?: string;
  [key: string]: unknown;
}

function ManifestTable({ manifest }: { manifest: unknown }) {
  if (manifest == null) return null;

  if (Array.isArray(manifest)) {
    if (manifest.length === 0) return null;
    const rows: Record<string, unknown>[] = manifest.map((m) =>
      m && typeof m === 'object' ? (m as Record<string, unknown>) : { value: m },
    );
    const cols = Array.from(
      rows.reduce((set, r) => {
        Object.keys(r).forEach((k) => set.add(k));
        return set;
      }, new Set<string>()),
    ).slice(0, 6);
    return (
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              {cols.map((c) => (
                <th key={c} scope="col">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {cols.map((c) => (
                  <td key={c}>
                    {typeof r[c] === 'object'
                      ? JSON.stringify(r[c])
                      : String(r[c] ?? '')}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  if (typeof manifest === 'object') {
    return (
      <dl className="kv">
        {Object.entries(manifest as Record<string, unknown>).map(([k, v]) => (
          <div key={k} className="kv-row">
            <dt>{k}</dt>
            <dd className="mono" title={typeof v === 'object' ? JSON.stringify(v) : String(v)}>
              {typeof v === 'object' ? JSON.stringify(v) : String(v)}
            </dd>
          </div>
        ))}
      </dl>
    );
  }

  return <p className="muted">{String(manifest)}</p>;
}

/**
 * Read-only static run report. Works from a plain file/static host:
 * fetches ./share_data.json and resolves every asset with relative URLs.
 * Never touches /api.
 */
export default function ShareReport() {
  const [data, setData] = useState<ShareData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedMap, setSelectedMap] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch('./share_data.json', { cache: 'no-cache' });
        if (!res.ok) throw new Error(`share_data.json → HTTP ${res.status}`);
        const json = (await res.json()) as ShareData;
        if (cancelled) return;
        const base =
          (typeof json.base === 'string' && json.base) ||
          (typeof json.assets_base === 'string' && json.assets_base) ||
          (typeof json.share_base === 'string' && json.share_base) ||
          '';
        setShareBase(base && !base.endsWith('/') ? `${base}/` : base);
        setData(json);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const run: Run | null = useMemo(() => {
    if (!data) return null;
    if (data.run && typeof data.run === 'object') return data.run as Run;
    // The file may itself be a run document.
    if (typeof (data as Record<string, unknown>).id === 'string') {
      return data as unknown as Run;
    }
    return null;
  }, [data]);

  const manifest = data?.manifest ?? run?.manifest;
  const coverage = data?.coverage ?? run?.coverage;

  if (error) {
    return (
      <div className="share-page">
        <div className="page">
          <div className="banner error" role="alert">
            <span>
              This share bundle is incomplete: {error}. Place share_data.json next to
              index.html.
            </span>
          </div>
        </div>
      </div>
    );
  }

  if (!data || !run) {
    return (
      <div className="share-page">
        <div className="page" aria-busy="true">
          <p className="muted">Loading shared report…</p>
        </div>
      </div>
    );
  }

  const nodes = run.nodes ?? [];
  const views = run.views ?? [];
  const maps = atlasEntries(run.atlas);
  const cost = totalCost(run);
  const doneCount = nodes.filter((n) => String(n.status) === 'done').length;

  return (
    <div className="share-page">
      <header className="share-hero">
        <div className="share-brand">
          <span className="brand-mark" aria-hidden="true">◆</span>
          Fast<span className="brand-accent">Texture</span>
          <span className="brand-tag">shared report</span>
        </div>
        <div className="share-title">
          <h1>{run.name || 'Texturing run'}</h1>
          <div className="share-title-meta">
            <StatusBadge status={run.status} />
            <span className="chip">{run.provider ?? '—'}</span>
            <span className="chip">{fmtTime(run.updated_at ?? run.created_at)}</span>
            {data.generated_at && (
              <span className="chip">shared {fmtTime(data.generated_at)}</span>
            )}
          </div>
        </div>
        <p className="share-blurb">
          {run.art_direction
            ? run.art_direction.length > 400
              ? `${run.art_direction.slice(0, 399)}…`
              : run.art_direction
            : 'Read-only report of a completed FastTexture pipeline run.'}
        </p>
      </header>

      <div className="share-stats" aria-label="Run summary">
        <div className="stat">
          <span className="stat-value">{doneCount}/{nodes.length || '—'}</span>
          <span className="stat-label">stages done</span>
        </div>
        <div className="stat">
          <span className="stat-value">{views.length}</span>
          <span className="stat-label">views</span>
        </div>
        <div className="stat">
          <span className="stat-value">{maps.length}</span>
          <span className="stat-label">texture maps</span>
        </div>
        <div className="stat">
          <span className="stat-value">{cost != null ? fmtCost(cost) : '—'}</span>
          <span className="stat-label">total cost</span>
        </div>
        <div className="stat">
          <span className="stat-value">
            {(coverage != null && fmtPercent(
              typeof coverage === 'object' && coverage !== null
                ? (coverage as Record<string, unknown>).percent
                : coverage,
            )) ||
              (typeof coverage === 'object' && coverage !== null
                ? '—'
                : '—')}
          </span>
          <span className="stat-label">coverage</span>
        </div>
      </div>

      {/* ---- 3D preview ------------------------------------------ */}
      <section className="share-section" aria-label="3D preview">
        <div className="share-section-head">
          <h2>Textured model</h2>
          <span className="muted">drag to orbit · scroll to zoom</span>
        </div>
        <div className="share-viewer">
          <ModelViewer
            url={artifactUrl(run.id, run.latest_preview_glb ?? '', run.updated_at)}
            label="Shared model preview"
            emptyTitle="No GLB in this share bundle"
            emptyHint="The shared folder does not include a preview model."
          />
        </div>
      </section>

      {/* ---- views contact sheet ---------------------------------- */}
      {views.length > 0 && (
        <section className="share-section" aria-label="Generated views">
          <div className="share-section-head">
            <h2>Generated views</h2>
            <span className="muted">clay ↔ generated contact sheet</span>
          </div>
          <div className="views-sheet">
            {views.map((view) => (
              <article key={view.id} className="view-shot">
                <header>
                  <strong>{view.name || view.id}</strong>
                  <StatusBadge status={view.status} />
                </header>
                <div className="view-shot-pair">
                  <figure>
                    <ArtifactImage
                      runId={run.id}
                      path={view.clay_path}
                      alt={`Clay for ${view.name ?? view.id}`}
                      fallbackText="clay"
                    />
                    <figcaption>clay</figcaption>
                  </figure>
                  <figure>
                    <ArtifactImage
                      runId={run.id}
                      path={view.generated_path}
                      alt={`Generated ${view.name ?? view.id}`}
                      fallbackText="generated"
                    />
                    <figcaption>generated</figcaption>
                  </figure>
                </div>
                <dl className="view-facts">
                  <div>
                    <dt>registration</dt>
                    <dd>{view.registration != null ? String(view.registration) : '—'}</dd>
                  </div>
                  <div>
                    <dt>confidence</dt>
                    <dd>{fmtPercent(view.confidence) ?? '—'}</dd>
                  </div>
                </dl>
                {view.prompt && (
                  <p className="view-prompt" title={view.prompt}>
                    {view.prompt.length > 180 ? `${view.prompt.slice(0, 179)}…` : view.prompt}
                  </p>
                )}
              </article>
            ))}
          </div>
        </section>
      )}

      {/* ---- atlas ------------------------------------------------ */}
      <section className="share-section" aria-label="UV atlas">
        <div className="share-section-head">
          <h2>UV atlas</h2>
          <span className="muted">
            {maps.length} map{maps.length === 1 ? '' : 's'}
          </span>
        </div>
        {maps.length === 0 ? (
          <EmptyState
            icon="▦"
            title="No atlas in this bundle"
            hint="The share folder did not include texture maps."
          />
        ) : (
          <div className="share-atlas">
            <AtlasGrid
              runId={run.id}
              atlas={run.atlas}
              selected={selectedMap}
              onSelect={(name) => setSelectedMap(name)}
              columns={Math.min(4, Math.max(2, maps.length))}
            />
            {(() => {
              const active = maps.find((m) => m.name === selectedMap) ?? maps[0];
              return (
                <aside className="map-inspector" aria-label="Selected map">
                  <h3>{active.name}</h3>
                  <p className="map-hint">{active.hint}</p>
                  <div className="map-preview">
                    <ArtifactImage
                      runId={run.id}
                      path={active.path}
                      alt={`${active.name} full size`}
                      fit="contain"
                      fallbackText="missing"
                    />
                  </div>
                  <dl className="kv">
                    <div className="kv-row">
                      <dt>file</dt>
                      <dd className="mono" title={active.path}>{active.path}</dd>
                    </div>
                    <div className="kv-row">
                      <dt>url</dt>
                      <dd className="mono" title={artifactUrl(run.id, active.path)}>
                        {artifactUrl(run.id, active.path).slice(0, 60)}
                      </dd>
                    </div>
                  </dl>
                </aside>
              );
            })()}
          </div>
        )}
      </section>

      {/* ---- manifest --------------------------------------------- */}
      <section className="share-section" aria-label="Manifest">
        <div className="share-section-head">
          <h2>Manifest</h2>
          <span className="muted">
            {nodes.length} stages · {run.references?.length ?? 0} references
          </span>
        </div>

        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Stage</th>
                <th scope="col">Status</th>
                <th scope="col">Provider</th>
                <th scope="col">Cost</th>
              </tr>
            </thead>
            <tbody>
              {nodes.length === 0 && (
                <tr>
                  <td colSpan={4} className="muted">No stage records in this report.</td>
                </tr>
              )}
              {nodes.map((n, i) => (
                <tr key={n.id ?? i}>
                  <td>{n.label ?? n.type ?? n.id}</td>
                  <td><StatusBadge status={n.status} /></td>
                  <td>{n.provider ?? '—'}</td>
                  <td>
                    {typeof n.cost === 'number' || n.cost != null
                      ? fmtCost(n.cost) ?? '—'
                      : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {(run.references?.length ?? 0) > 0 && (
          <>
            <span className="port-label">references</span>
            <div className="share-refs">
              {(run.references ?? []).map((ref, i) => (
                <figure key={`${ref}-${i}`}>
                  <ArtifactImage runId={run.id} path={ref} alt={`Reference ${i + 1}`} fallbackText="?" />
                  <figcaption>{i + 1}. {ref.split(/[\\/]/).pop()}</figcaption>
                </figure>
              ))}
            </div>
          </>
        )}

        {manifest != null && (
          <>
            <span className="port-label">manifest</span>
            <ManifestTable manifest={manifest} />
          </>
        )}
      </section>

      {/* ---- coverage --------------------------------------------- */}
      {coverage != null && (
        <section className="share-section" aria-label="Coverage">
          <div className="share-section-head">
            <h2>Coverage</h2>
          </div>
          {typeof coverage === 'string' ? (
            <div className="share-coverage-img">
              <ArtifactImage
                runId={run.id}
                path={coverage}
                alt="Coverage heat map"
                fit="contain"
                fallbackText="coverage image missing"
              />
            </div>
          ) : typeof coverage === 'number' ? (
            <div className="coverage-panel">
              <div className="coverage-big">{fmtPercent(coverage) ?? '—'}</div>
            </div>
          ) : (
            <div className="coverage-panel">
              {(() => {
                const rec = coverage as Record<string, unknown>;
                const pct = rec.percent ?? rec.coverage ?? rec.value;
                const heat =
                  (typeof rec.heat === 'string' && rec.heat) ||
                  (typeof rec.image === 'string' && rec.image) ||
                  (typeof rec.path === 'string' && rec.path);
                return (
                  <>
                    {pct != null && (
                      <div className="coverage-big">{fmtPercent(pct) ?? String(pct)}</div>
                    )}
                    {heat && (
                      <div className="share-coverage-img">
                        <ArtifactImage
                          runId={run.id}
                          path={heat}
                          alt="Coverage heat map"
                          fit="contain"
                          fallbackText="coverage image missing"
                        />
                      </div>
                    )}
                    {!pct && !heat && (
                      <pre className="json-block">{JSON.stringify(coverage, null, 2)}</pre>
                    )}
                  </>
                );
              })()}
            </div>
          )}
        </section>
      )}

      {/* ---- logs -------------------------------------------------- */}
      {(run.logs?.length ?? 0) > 0 && (
        <section className="share-section" aria-label="Logs">
          <div className="share-section-head">
            <h2>Run log</h2>
          </div>
          <LogList logs={run.logs ?? []} maxHeight={260} />
        </section>
      )}

      <footer className="share-foot">
        <span>FastTexture shared report · static, read-only</span>
        <span className="mono">{run.id}</span>
      </footer>
    </div>
  );
}
