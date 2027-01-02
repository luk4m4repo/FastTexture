import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, artifactUrl } from '../api';
import { useStore } from '../store';
import type { GalleryItem, Run } from '../types';
import EmptyState from './EmptyState';

const CATEGORY_LABELS: Record<string, string> = {
  look: 'Look sheet',
  views: 'Generated views',
  registration: 'Registration overlays',
  pbr: 'PBR maps',
  bake: 'Bake maps',
  package: 'Package',
  clay: 'Clay guides',
  guides: 'Guide maps',
  references: 'References',
  other: 'Other',
};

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
 * Gallery of every image artifact in the run (generated views/look sheets,
 * overlays, guides, PBR maps, bake maps, package, references) with category,
 * view, version, search and latest-only filters + fullscreen arrow-key viewer.
 */
export default function GalleryTab({ run }: { run: Run }) {
  const pushToast = useStore((s) => s.pushToast);
  const stageRef = useRef<HTMLDivElement>(null);
  const [stageFs, setStageFs] = useState(false);
  useEffect(() => {
    const onChange = () => setStageFs(document.fullscreenElement === stageRef.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);
  const [items, setItems] = useState<GalleryItem[]>([]);
  const [categories, setCategories] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [category, setCategory] = useState<string>('all');
  const [viewFilter, setViewFilter] = useState<string>('all');
  const [versionFilter, setVersionFilter] = useState<string>('all');
  const [search, setSearch] = useState('');
  const [latestOnly, setLatestOnly] = useState(false);
  const [sort, setSort] = useState<'category' | 'newest' | 'label'>('category');
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.gallery(run.id) as unknown as {
        items?: GalleryItem[]; categories?: Record<string, number>;
      };
      setItems(Array.isArray(res?.items) ? res.items : []);
      setCategories(res?.categories ?? {});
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
  }, [load, run.updated_at]);

  useEffect(() => {
    void load();
  }, [load, run.active_action]);

  const viewsList = useMemo(
    () => Array.from(new Set(items.map((i) => i.view).filter(Boolean))),
    [items],
  );
  const versionsList = useMemo(
    () => Array.from(new Set(items.map((i) => i.version).filter((v): v is number => v != null)))
      .sort((a, b) => a - b),
    [items],
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const out = items.filter((it) => {
      if (category !== 'all' && it.category !== category) return false;
      if (viewFilter !== 'all' && it.view !== viewFilter) return false;
      if (versionFilter !== 'all' && String(it.version ?? '') !== versionFilter) return false;
      if (latestOnly && !it.current) return false;
      if (q) {
        const hay = [
          it.label, it.category, it.view, it.map, it.image, it.prompt,
          it.provider, it.status,
        ].join(' ').toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    if (sort === 'label') out.sort((a, b) => a.label.localeCompare(b.label));
    else if (sort === 'newest') out.sort((a, b) => String(b.created_at ?? '').localeCompare(String(a.created_at ?? '')));
    return out;
  }, [items, category, viewFilter, versionFilter, latestOnly, search, sort]);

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
      if (e.key === 'Escape') { e.preventDefault(); setOpenId(null); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [openId, step]);

  if (loading && items.length === 0) {
    return (
      <div className="gallery-tab">
        <EmptyState compact icon="⊞" title="Loading gallery…" hint="Scanning all project images." />
      </div>
    );
  }

  const cats = Object.keys(categories);

  return (
    <div className="gallery-tab">
      <div className="gallery-filters">
        <input
          type="search"
          className="input input-sm gallery-search"
          placeholder="Search label, view, map, prompt, path…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Search gallery"
        />
        <select className="input input-sm" value={category}
                onChange={(e) => setCategory(e.target.value)} aria-label="Category filter">
          <option value="all">All categories ({items.length})</option>
          {cats.map((c) => (
            <option key={c} value={c}>{CATEGORY_LABELS[c] ?? c} ({categories[c]})</option>
          ))}
        </select>
        <select className="input input-sm" value={viewFilter}
                onChange={(e) => setViewFilter(e.target.value)} aria-label="View filter">
          <option value="all">All views</option>
          {viewsList.map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
        <select className="input input-sm" value={versionFilter}
                onChange={(e) => setVersionFilter(e.target.value)} aria-label="Version filter">
          <option value="all">All versions</option>
          {versionsList.map((v) => <option key={v} value={String(v)}>v{v}</option>)}
        </select>
        <select className="input input-sm" value={sort}
                onChange={(e) => setSort(e.target.value as 'category' | 'newest' | 'label')}
                aria-label="Sort gallery">
          <option value="category">Group by category</option>
          <option value="newest">Newest first</option>
          <option value="label">Label A→Z</option>
        </select>
        <label className="checkbox-inline" title="Only active/current files (latest bake, current views, current answer maps)">
          <input type="checkbox" checked={latestOnly}
                 onChange={(e) => setLatestOnly(e.target.checked)} />
          current only
        </label>
        <button type="button" className="btn btn-ghost btn-sm"
                onClick={() => { setLoading(true); void load(); }}>
          ⟳ Refresh
        </button>
      </div>

      <div className="gallery-cats" role="group" aria-label="Category chips">
        <button type="button" className={`chip-btn ${category === 'all' ? 'is-active' : ''}`}
                onClick={() => setCategory('all')}>All {items.length}</button>
        {cats.map((c) => (
          <button key={c} type="button"
                  className={`chip-btn ${category === c ? 'is-active' : ''}`}
                  onClick={() => setCategory(c)}>
            {CATEGORY_LABELS[c] ?? c} {categories[c]}
          </button>
        ))}
      </div>

      <div className="gallery-bar">
        <span className="muted">
          Showing {filtered.length} of {items.length} images
          {search && ` · “${search}”`}
        </span>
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
          title="No matching images"
          hint="Adjust the filters or clear the search."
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
                className={`gallery-card ${item.current ? 'is-active' : ''}`}
                onClick={() => setOpenId(item.id)}
                title="Open fullscreen gallery (← / → to browse)"
              >
                <div className="gallery-thumb">
                  <img src={artifactUrl(run.id, item.image, run.updated_at)} alt={item.label} loading="lazy" />
                  <span className="gallery-cat-badge">{CATEGORY_LABELS[item.category] ?? item.category}</span>
                  {item.version != null && <span className="gallery-ver">v{item.version}</span>}
                  {item.current && <span className="gallery-current">current</span>}
                </div>
                <div className="gallery-meta">
                  <strong>{item.label}</strong>
                  <div className="gallery-chips">
                    {item.map && <span className="chip">{item.map}</span>}
                    {typeof prov.provider === 'string' && prov.provider && (
                      <span className="chip">{prov.provider}</span>
                    )}
                    {item.category === 'views' && dec && (
                      <span className={`chip reg-${dec}`} title={String((item.registration as Record<string, unknown>)?.reason ?? '')}>
                        {dec}{iou != null ? ` · ${iou.toFixed(3)}` : ''}
                      </span>
                    )}
                    {item.status && item.category !== 'views' && (
                      <span className="chip">{item.status}</span>
                    )}
                  </div>
                  {item.prompt && (
                    <p className="gallery-prompt">
                      {item.prompt.replace(/\s+/g, ' ').slice(0, 110)}…
                    </p>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      )}

      {current && (
        <div className="lightbox" role="dialog" aria-modal="true"
             aria-label={`Image viewer: ${current.label}`}
             onClick={() => setOpenId(null)}>
          <div className="lb-top" onClick={(e) => e.stopPropagation()}>
            <div className="lb-title">
              <strong>{current.label}</strong>
              <span className="chip">{CATEGORY_LABELS[current.category] ?? current.category}</span>
              {current.current && <span className="chip reg-accept">current</span>}
              {current.category === 'views' && regDecision(current) && (
                <span className={`chip reg-${regDecision(current)}`}>
                  {regDecision(current)}{regIou(current) != null ? ` · IoU ${regIou(current)!.toFixed(3)}` : ''}
                </span>
              )}
            </div>
            <div className="lb-top-actions">
              <span className="lb-counter">{openIndex + 1} / {filtered.length}</span>
              <button type="button" className="btn btn-ghost btn-sm"
                      title="Fullscreen the image"
                      onClick={() => {
                        const el = stageRef.current;
                        if (!el) return;
                        if (document.fullscreenElement === el) void document.exitFullscreen();
                        else void el.requestFullscreen?.();
                      }}>
                {stageFs ? 'Exit fullscreen' : 'Fullscreen'}
              </button>
              <button type="button" className="btn btn-ghost btn-sm" title="Copy prompt" disabled={!current.prompt}
                      onClick={async () => {
                        try { await navigator.clipboard.writeText(current.prompt); pushToast('success', 'Prompt copied.'); }
                        catch { pushToast('error', 'Could not copy prompt.'); }
                      }}>
                ⧉ Copy prompt
              </button>
              <a className="btn btn-ghost btn-sm" href={artifactUrl(run.id, current.image, run.updated_at)}
                 target="_blank" rel="noreferrer" title="Open original file in a new tab">
                ↗ Original
              </a>
              <button type="button" className="btn btn-ghost btn-sm" title="Close (Esc)"
                      onClick={() => setOpenId(null)}>
                ✕ Close
              </button>
            </div>
          </div>

          <div className="lb-body" onClick={(e) => e.stopPropagation()}>
            <button type="button" className="lb-nav lb-prev" aria-label="Previous image (Left arrow)"
                    onClick={() => step(-1)} disabled={filtered.length < 2}>‹</button>
            <div className="lb-stage" ref={stageRef}>
              <img src={artifactUrl(run.id, current.image, run.updated_at)} alt={current.label} />
            </div>
            <button type="button" className="lb-nav lb-next" aria-label="Next image (Right arrow)"
                    onClick={() => step(1)} disabled={filtered.length < 2}>›</button>

            <aside className="lb-info">
              <div className="lb-section">
                <h4>Details</h4>
                <dl className="kv">
                  <div className="kv-row"><dt>category</dt><dd>{CATEGORY_LABELS[current.category] ?? current.category}</dd></div>
                  {current.view && <div className="kv-row"><dt>view</dt><dd>{current.view}</dd></div>}
                  {current.map && <div className="kv-row"><dt>map</dt><dd>{current.map}</dd></div>}
                  {current.version != null && <div className="kv-row"><dt>version</dt><dd>v{current.version}</dd></div>}
                  <div className="kv-row"><dt>provider</dt><dd>{String(current.provenance?.provider ?? '—')}</dd></div>
                  <div className="kv-row"><dt>created</dt><dd>{fmtTime(current.created_at)}</dd></div>
                  {current.provenance?.latency_ms != null && (
                    <div className="kv-row"><dt>latency</dt><dd>{String(current.provenance.latency_ms)} ms</dd></div>
                  )}
                  <div className="kv-row"><dt>path</dt><dd className="mono">{current.image}</dd></div>
                </dl>
              </div>

              {current.registration && (
                <div className="lb-section">
                  <h4>Registration</h4>
                  <p className="lb-reg-reason">
                    {String((current.registration as Record<string, unknown>).reason ?? '')}
                  </p>
                  {current.overlay && (
                    <figure className="lb-overlay">
                      <img src={artifactUrl(run.id, current.overlay, run.updated_at)} alt="Registration overlay" />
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
                      <span key={r} className="chip" title={r}>{shortName(r)}</span>
                    ))}
                  </div>
                </div>
              )}

              {current.prompt && (
                <div className="lb-section lb-prompt-section">
                  <h4>Prompt</h4>
                  <pre className="lb-prompt">{current.prompt}</pre>
                </div>
              )}
            </aside>
          </div>
        </div>
      )}
    </div>
  );
}
