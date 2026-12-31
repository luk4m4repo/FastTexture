import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, artifactUrl } from '../api';
import { useStore } from '../store';
import type { GalleryItem, Run } from '../types';
import EmptyState from './EmptyState';

type Filter = 'all' | 'view' | 'style';

function fmtTime(iso?: string): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

function shortName(path: string): string {
  return path.split('/').pop() || path;
}

function regDecision(item: GalleryItem): string | null {
  const reg = item.registration;
  if (!reg || typeof reg !== 'object') return null;
  const d = (reg as Record<string, unknown>).decision;
  return typeof d === 'string' ? d : null;
}

function regIou(item: GalleryItem): number | null {
  const reg = item.registration;
  if (!reg || typeof reg !== 'object') return null;
  const v = (reg as Record<string, unknown>).iou;
  return typeof v === 'number' ? v : null;
}

/**
 * Gallery of every generated iteration (look sheet + every view version) with
 * prompt, refs and registration metadata, plus a fullscreen lightbox that
 * browses with ← / → keys.
 */
export default function GalleryTab({ run }: { run: Run }) {
  const pushToast = useStore((s) => s.pushToast);
  const [items, setItems] = useState<GalleryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('all');
  const [openId, setOpenId] = useState<string | null>(null);
  const [showLocked, setShowLocked] = useState(false);

  useEffect(() => {
    setShowLocked(false);
  }, [openId]);

  const load = useCallback(async () => {
    try {
      const res = await api.gallery(run.id);
      setItems(Array.isArray(res?.items) ? res.items : []);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [run.id]);

  useEffect(() => {
    setLoading(true);
    void load();
  }, [load, run.updated_at, run.style_sheet, run.views?.length]);

  // Refresh when an action finishes (run.updated_at changes anyway, but the
  // SSE/poll cadence can lag a moment behind the action response).
  useEffect(() => {
    void load();
  }, [load, run.active_action]);

  const filtered = useMemo(
    () =>
      items.filter((it) =>
        filter === 'all' ? true : filter === 'style' ? it.kind === 'style_sheet' : it.kind === 'view',
      ),
    [items, filter],
  );

  const openIndex = openId ? filtered.findIndex((i) => i.id === openId) : -1;
  const current = openIndex >= 0 ? filtered[openIndex] : null;

  const step = useCallback(
    (delta: number) => {
      if (!openId || filtered.length === 0) return;
      const idx = filtered.findIndex((i) => i.id === openId);
      if (idx < 0) return;
      const next = (idx + delta + filtered.length) % filtered.length;
      setOpenId(filtered[next].id);
    },
    [filtered, openId],
  );

  useEffect(() => {
    if (!openId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setOpenId(null);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        step(-1);
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        step(1);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [openId, step]);

  if (loading && items.length === 0) {
    return (
      <div className="gallery-tab">
        <EmptyState compact icon="⊞" title="Loading gallery…" hint="Scanning generated iterations." />
      </div>
    );
  }

  const counts = {
    all: items.length,
    style: items.filter((i) => i.kind === 'style_sheet').length,
    view: items.filter((i) => i.kind === 'view').length,
  };

  return (
    <div className="gallery-tab">
      <div className="gallery-bar">
        <div className="seg" role="group" aria-label="Gallery filter">
          {(
            [
              ['all', `All ${counts.all}`],
              ['style', `Look sheet ${counts.style}`],
              ['view', `Views ${counts.view}`],
            ] as Array<[Filter, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={filter === id ? 'is-active' : ''}
              aria-pressed={filter === id}
              onClick={() => setFilter(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => {
            setLoading(true);
            void load();
          }}
        >
          ⟳ Refresh
        </button>
      </div>

      {error && (
        <div className="banner warn" role="status">
          <span>Gallery refresh failed — {error}</span>
        </div>
      )}

      {filtered.length === 0 ? (
        <EmptyState
          compact
          icon="⊞"
          title="No generated images yet"
          hint="Run Next to generate the look sheet and views. Every iteration is kept here with its prompt and references."
        />
      ) : (
        <div className="gallery-grid">
          {filtered.map((item) => {
            const dec = regDecision(item);
            const iou = regIou(item);
            const prov = item.provenance ?? {};
            return (
              <button
                key={item.id}
                type="button"
                className={`gallery-card ${item.active ? 'is-active' : ''}`}
                onClick={() => setOpenId(item.id)}
                title="Open fullscreen gallery (← / → to browse)"
              >
                <div className="gallery-thumb">
                  <img
                    src={artifactUrl(run.id, item.image)}
                    alt={item.label}
                    loading="lazy"
                  />
                  <span className="gallery-ver">v{item.version}</span>
                  {item.active && <span className="gallery-current">current</span>}
                </div>
                <div className="gallery-meta">
                  <strong>{item.label}</strong>
                  <div className="gallery-chips">
                    {typeof prov.provider === 'string' && (
                      <span className="chip">{prov.provider}</span>
                    )}
                    {item.kind === 'view' && dec && (
                      <span
                        className={`chip reg-${dec}`}
                        title={String((item.registration as Record<string, unknown>)?.reason ?? '')}
                      >
                        {dec}
                        {iou != null ? ` · ${iou.toFixed(3)}` : ''}
                      </span>
                    )}
                    {item.status && item.kind === 'view' && (
                      <span className="chip">{item.status}</span>
                    )}
                  </div>
                  <p className="gallery-prompt">
                    {item.prompt
                      ? item.prompt.replace(/\s+/g, ' ').slice(0, 110) + '…'
                      : 'Prompt not recorded for this earlier iteration.'}
                  </p>
                </div>
              </button>
            );
          })}
        </div>
      )}

      {current && (
        <div
          className="lightbox"
          role="dialog"
          aria-modal="true"
          aria-label={`Image viewer: ${current.label}`}
          onClick={() => setOpenId(null)}
        >
          <div className="lb-top" onClick={(e) => e.stopPropagation()}>
            <div className="lb-title">
              <strong>{current.label}</strong>
              {current.active && <span className="chip reg-accept">current</span>}
              {current.kind === 'view' && regDecision(current) && (
                <span className={`chip reg-${regDecision(current)}`}>
                  {regDecision(current)}
                  {regIou(current) != null ? ` · IoU ${regIou(current)!.toFixed(3)}` : ''}
                </span>
              )}
            </div>
            <div className="lb-top-actions">
              <span className="lb-counter">
                {openIndex + 1} / {filtered.length}
              </span>
              {current.kind === 'view' && current.locked && (
                <button
                  type="button"
                  className={`btn btn-sm ${showLocked ? 'btn-primary' : 'btn-ghost'}`}
                  title="Toggle between the raw AI output and the silhouette-locked image that is projected onto the mesh"
                  onClick={() => setShowLocked((v) => !v)}
                >
                  {showLocked ? 'Locked ✓' : 'Raw'}
                </button>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                title="Toggle browser fullscreen"
                onClick={() => {
                  if (document.fullscreenElement) void document.exitFullscreen();
                  else void document.documentElement.requestFullscreen?.();
                }}
              >
                ⛶ Fullscreen
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                title="Copy prompt"
                disabled={!current.prompt}
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(current.prompt);
                    pushToast('success', 'Prompt copied.');
                  } catch {
                    pushToast('error', 'Could not copy prompt.');
                  }
                }}
              >
                ⧉ Copy prompt
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                title="Close (Esc)"
                onClick={() => setOpenId(null)}
              >
                ✕ Close
              </button>
            </div>
          </div>

          <div className="lb-body" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              className="lb-nav lb-prev"
              aria-label="Previous image (Left arrow)"
              onClick={() => step(-1)}
              disabled={filtered.length < 2}
            >
              ‹
            </button>
            <div className="lb-stage">
              <img
                src={artifactUrl(
                  run.id,
                  showLocked && current.locked ? current.locked : current.image,
                )}
                alt={current.label}
              />
            </div>
            <button
              type="button"
              className="lb-nav lb-next"
              aria-label="Next image (Right arrow)"
              onClick={() => step(1)}
              disabled={filtered.length < 2}
            >
              ›
            </button>

            <aside className="lb-info">
              <div className="lb-section">
                <h4>Iteration</h4>
                <dl className="kv">
                  <div className="kv-row"><dt>kind</dt><dd>{current.kind === 'style_sheet' ? 'style look sheet' : 'view'}</dd></div>
                  <div className="kv-row"><dt>version</dt><dd>v{current.version}</dd></div>
                  <div className="kv-row"><dt>provider</dt><dd>{String(current.provenance?.provider ?? '—')}</dd></div>
                  <div className="kv-row"><dt>model</dt><dd>{String(current.provenance?.model ?? '—')}</dd></div>
                  <div className="kv-row"><dt>created</dt><dd>{fmtTime(current.created_at)}</dd></div>
                  {current.provenance?.latency_ms != null && (
                    <div className="kv-row"><dt>latency</dt><dd>{String(current.provenance.latency_ms)} ms</dd></div>
                  )}
                  <div className="kv-row"><dt>folder</dt><dd className="mono">{current.image.split('/').slice(0, -1).join('/')}</dd></div>
                </dl>
              </div>

              {current.kind === 'view' && current.registration && (
                <div className="lb-section">
                  <h4>Registration</h4>
                  <p className="lb-reg-reason">
                    {String((current.registration as Record<string, unknown>).reason ?? '')}
                  </p>
                  {current.overlay && (
                    <figure className="lb-overlay">
                      <img src={artifactUrl(run.id, current.overlay)} alt="Registration overlay" />
                      <figcaption>clay mask vs generated silhouette</figcaption>
                    </figure>
                  )}
                </div>
              )}

              {current.refs.length > 0 && (
                <div className="lb-section">
                  <h4>References attached ({current.refs.length})</h4>
                  <div className="lb-refs">
                    {current.refs.map((r) => (
                      <span key={r} className="chip" title={r}>
                        {shortName(r)}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              <div className="lb-section lb-prompt-section">
                <h4>Prompt</h4>
                {current.prompt ? (
                  <pre className="lb-prompt">{current.prompt}</pre>
                ) : (
                  <p className="muted">
                    Prompt not recorded for this earlier iteration. New generations
                    save prompt.txt + refs.json in the iteration folder.
                  </p>
                )}
              </div>
            </aside>
          </div>
        </div>
      )}
    </div>
  );
}
