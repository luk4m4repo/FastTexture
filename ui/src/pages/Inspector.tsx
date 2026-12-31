import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import ActionButton from '../components/ActionButton';
import ArtifactImage from '../components/ArtifactImage';
import EmptyState from '../components/EmptyState';
import StatusBadge from '../components/StatusBadge';
import { PIPELINE, downstreamOf, nodeInfo } from '../graph/topology';
import { useStore } from '../store';
import type { Run, RunNode, RunView } from '../types';
import {
  clip,
  copyText,
  fmtCost,
  fmtPercent,
  fmtTime,
  nodeLabel,
  normalizeArtifacts,
  normalizeSockets,
} from '../util';

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

function useBusy(): [Record<string, boolean>, (key: string, fn: () => Promise<unknown>) => Promise<void>] {
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const run = useCallback(async (key: string, fn: () => Promise<unknown>) => {
    setBusy((b) => ({ ...b, [key]: true }));
    try {
      await fn();
    } finally {
      setBusy((b) => ({ ...b, [key]: false }));
    }
  }, []);
  return [busy, run];
}

function noteKey(runId: string, viewId: string): string {
  return `ft.note.${runId}.${viewId}`;
}

function loadNote(runId: string, viewId: string): string {
  try {
    return window.localStorage.getItem(noteKey(runId, viewId)) ?? '';
  } catch {
    return '';
  }
}

function saveNote(runId: string, viewId: string, value: string): void {
  try {
    window.localStorage.setItem(noteKey(runId, viewId), value);
  } catch {
    /* storage unavailable — note simply stays in memory */
  }
}

function Section({
  title,
  children,
  actions,
  id,
}: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
  id?: string;
}) {
  return (
    <section className="insp-section" aria-label={title}>
      <div className="insp-head">
        <h3 id={id}>{title}</h3>
        {actions && <div className="insp-head-actions">{actions}</div>}
      </div>
      <div className="insp-body">{children}</div>
    </section>
  );
}

function ParamsTable({ params }: { params: Record<string, unknown> }) {
  const entries = Object.entries(params ?? {});
  if (entries.length === 0) return <p className="muted">No parameters.</p>;
  return (
    <dl className="kv">
      {entries.map(([k, v]) => (
        <div key={k} className="kv-row">
          <dt>{k}</dt>
          <dd title={typeof v === 'object' ? JSON.stringify(v) : String(v)}>
            {typeof v === 'object' ? JSON.stringify(v) : String(v)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/* ------------------------------------------------------------------ */
/* view card                                                           */
/* ------------------------------------------------------------------ */

function ViewCard({
  run,
  view,
  selected,
  onSelect,
}: {
  run: Run;
  view: RunView;
  selected: boolean;
  onSelect: () => void;
}) {
  const runAction = useStore((s) => s.runAction);
  const [busy, withBusy] = useBusy();
  const [note, setNote] = useState(() => loadNote(run.id, view.id));

  useEffect(() => {
    setNote(loadNote(run.id, view.id));
  }, [run.id, view.id]);

  const locked = view.locked === true;
  const status = view.status ?? 'pending';
  const reg =
    view.registration && typeof view.registration === 'object'
      ? (view.registration as Record<string, unknown>)
      : null;
  const regDecision =
    reg && typeof reg.decision === 'string'
      ? reg.decision
      : typeof view.registration === 'string'
        ? view.registration
        : null;
  const regIou = reg && typeof reg.iou === 'number' ? reg.iou : null;
  const regReason = reg && typeof reg.reason === 'string' ? reg.reason : '';
  const regConfidence =
    reg && typeof reg.confidence === 'number'
      ? reg.confidence
      : typeof view.confidence === 'number'
        ? view.confidence
        : null;
  const regOverlay = reg && typeof reg.overlay === 'string' ? reg.overlay : null;

  function setNoteValue(value: string) {
    setNote(value);
    saveNote(run.id, view.id, value);
  }

  const act = (key: string, body: Record<string, unknown>, msg: string) =>
    withBusy(key, async () => {
      await runAction(run.id, { ...body, view: view.id, note: note || undefined }, {
        successMessage: msg,
      });
    });

  return (
    <article
      className={`view-card ${selected ? 'is-selected' : ''} ${locked ? 'is-locked' : ''}`}
      aria-label={`View ${view.name ?? view.id}`}
    >
      <header className="view-head" onClick={onSelect}>
        <strong>{view.name || view.id}</strong>
        <StatusBadge status={status} />
        {locked && (
          <span className="view-lock" title="Locked">
            🔒 locked
          </span>
        )}
      </header>

      <div className="view-shots">
        <figure>
          <ArtifactImage
            runId={run.id}
            path={view.clay_path}
            alt={`Clay reference for ${view.name ?? view.id}`}
            fallbackText="no clay"
          />
          <figcaption>clay</figcaption>
        </figure>
        <figure>
          <ArtifactImage
            runId={run.id}
            path={view.generated_path}
            alt={`Generated view ${view.name ?? view.id}`}
            fallbackText="not generated"
          />
          <figcaption>generated</figcaption>
        </figure>
      </div>

      <dl
        className="view-facts"
        title="Registration compares the generated image's silhouette with the clay guide mask. IoU is their overlap (1 = identical shape). accept = usable, needs_review = borderline, reject = too far off to bake."
      >
        <div>
          <dt>registration</dt>
          <dd>
            {regDecision ?? '—'}
            {regIou != null && <span className="muted"> · IoU {regIou.toFixed(3)}</span>}
          </dd>
        </div>
        <div>
          <dt>confidence</dt>
          <dd>{fmtPercent(regConfidence) ?? '—'}</dd>
        </div>
      </dl>

      {regReason && <p className="view-reg-note">↳ {regReason}</p>}

      {regOverlay && (
        <figure className="view-overlay" title="Registration overlay: compares the generated silhouette with the clay guide mask.">
          <ArtifactImage
            runId={run.id}
            path={regOverlay}
            alt={`Registration overlay for ${view.name ?? view.id}`}
            fallbackText="no overlay"
          />
          <figcaption>registration overlay</figcaption>
        </figure>
      )}

      {view.prompt && (
        <p className="view-prompt" title={view.prompt}>
          {clip(view.prompt, 160)}
        </p>
      )}

      <label className="visually-hidden" htmlFor={`note-${view.id}`}>
        Note for view {view.name ?? view.id}
      </label>
      <textarea
        id={`note-${view.id}`}
        className="textarea textarea-sm"
        rows={2}
        placeholder="Note sent with actions on this view…"
        value={note}
        onChange={(e) => setNoteValue(e.target.value)}
      />

      <div className="view-actions">
        <ActionButton
          size="sm"
          variant="success"
          busy={busy.accept}
          disabled={locked}
          title="Include this view in PBR and the final baked texture."
          onClick={() => act('accept', { action: 'accept_view' }, 'View accepted.')}
        >
          Accept
        </ActionButton>
        <ActionButton
          size="sm"
          variant="danger"
          busy={busy.reject}
          disabled={locked}
          title="Exclude this view from PBR and baking (keep the file, just don't use it)."
          onClick={() => act('reject', { action: 'reject_view' }, 'View rejected.')}
        >
          Reject
        </ActionButton>
        <ActionButton
          size="sm"
          busy={busy.lock}
          title="Lock protects this view from being overwritten by Retry."
          onClick={() =>
            act('lock', { action: 'lock', locked: !locked }, locked ? 'View unlocked.' : 'View locked.')
          }
        >
          {locked ? 'Unlock' : 'Lock'}
        </ActionButton>
        <ActionButton
          size="sm"
          busy={busy.retry}
          title="Regenerate only this view (one new image call). Its PBR and the final bake become stale."
          onClick={() => act('retry', { action: 'retry' }, 'Retry queued for this view.')}
        >
          Retry
        </ActionButton>
        <ActionButton
          size="sm"
          variant="ghost"
          icon="⧉"
          onClick={async () => {
            const ok = await copyText(view.prompt ?? '');
            useStore.getState().pushToast(
              ok ? 'success' : 'error',
              ok ? 'Prompt copied.' : 'Could not copy prompt.',
            );
          }}
        >
          Copy prompt
        </ActionButton>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* inspector                                                           */
/* ------------------------------------------------------------------ */

interface Props {
  run: Run;
}

export default function Inspector({ run }: Props) {
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const selectedViewId = useStore((s) => s.selectedViewId);
  const selectNode = useStore((s) => s.selectNode);
  const selectView = useStore((s) => s.selectView);
  const saveArtDirection = useStore((s) => s.saveArtDirection);
  const saveSettings = useStore((s) => s.saveSettings);
  const runAction = useStore((s) => s.runAction);
  const navigate = useNavigate();
  const [busy, withBusy] = useBusy();

  /* ---- art direction ------------------------------------------- */
  const [direction, setDirection] = useState(run.art_direction ?? '');
  useEffect(() => {
    setDirection(run.art_direction ?? '');
  }, [run.art_direction, run.id]);
  const directionDirty = direction !== (run.art_direction ?? '');

  /* ---- settings -------------------------------------------------- */
  const budgetObj =
    run.budget && typeof run.budget === 'object' ? run.budget : null;
  const maxCallsNow = budgetObj?.max_paid_calls != null ? String(budgetObj.max_paid_calls) : '';
  const paidCallsNow = budgetObj?.paid_calls;
  const [provider, setProvider] = useState(run.provider ?? 'opencode');
  const [seed, setSeed] = useState(run.seed != null ? String(run.seed) : '');
  const [maxCalls, setMaxCalls] = useState(maxCallsNow);
  useEffect(() => {
    setProvider(run.provider ?? 'opencode');
    setSeed(run.seed != null ? String(run.seed) : '');
    setMaxCalls(maxCallsNow);
  }, [run.provider, run.seed, run.id, maxCallsNow]);
  const settingsDirty =
    provider !== (run.provider ?? 'opencode') ||
    seed !== (run.seed != null ? String(run.seed) : '') ||
    maxCalls !== maxCallsNow;

  /* ---- selected node -------------------------------------------- */
  const slot = useMemo(
    () => PIPELINE.find((d) => d.id === selectedNodeId) ?? null,
    [selectedNodeId],
  );
  const node: RunNode | undefined = useMemo(() => {
    if (!selectedNodeId) return undefined;
    return (run.nodes ?? []).find(
      (n) => n.id === selectedNodeId || n.label === selectedNodeId,
    );
  }, [run.nodes, selectedNodeId]);

  const staleTargets = useMemo(() => {
    if (!slot) return [];
    const downstream = downstreamOf(slot.id);
    return downstream.filter((d) => {
      const rn = (run.nodes ?? []).find(
        (n) => n.id === d.id || n.label === d.label,
      );
      const st = String(rn?.status ?? '').toLowerCase();
      return st === 'done' || st === 'needs_review' || st === 'approved';
    });
  }, [slot, run.nodes]);

  const views = run.views ?? [];
  const nextLabel =
    typeof run.next_action === 'string' && run.next_action
      ? clip(run.next_action, 64)
      : 'Continue';

  const doAction = (key: string, body: Record<string, unknown>, msg?: string) =>
    withBusy(key, () => runAction(run.id, body, { successMessage: msg }));

  const stage = String(run.status ?? '').toLowerCase();
  const canBake = ['bake', 'coverage', 'package', 'share', 'done'].includes(stage);
  const canPackage = ['package', 'share', 'done'].includes(stage);
  const canShare = ['share', 'done'].includes(stage);
  const showApprove = stage === 'needs_review';

  return (
    <div className="inspector" aria-label="Run inspector">
      {/* ---- primary action ---------------------------------------- */}
      <Section title="Continue">
        <p className="insp-next-desc" aria-live="polite">
          {run.next_action
            ? run.next_action
            : 'The pipeline reports no pending action right now.'}
        </p>
        <div className="insp-primary">
          <ActionButton
            variant="primary"
            size="lg"
            busy={busy.next}
            disabled={!run.next_action}
            title="Run the next pipeline step (see the description above). Long steps stream progress in the live bar and Logs tab."
            onClick={() => doAction('next', { action: 'next' }, 'Step advanced.')}
          >
            ▶ {nextLabel}
          </ActionButton>
        </div>
        <p className="insp-help">
          The flow runs top to bottom: geometry → look sheet → all views → PBR → bake →
          package → share. <strong>Next</strong> runs the active step. After all views are
          generated, use each view&apos;s <strong>Retry</strong> to redo only the ones you
          dislike, then continue.
        </p>
        <div className="insp-stage-actions">
          {showApprove && (
            <ActionButton
              size="sm"
              busy={busy.approve}
              title="Confirm the look sheet and continue to view generation."
              onClick={() =>
                doAction('approve', { action: 'approve_style' }, 'Style approved.')
              }
            >
              Approve style
            </ActionButton>
          )}
          <ActionButton
            size="sm"
            busy={busy.bake}
            disabled={!canBake}
            title={
              canBake
                ? 'Project the accepted views onto the UV atlas and write the final texture maps. Free and repeatable.'
                : 'Bake becomes available after PBR (or run Next through the pipeline until Surface Bake).'
            }
            onClick={() => doAction('bake', { action: 'bake' }, 'Bake started.')}
          >
            Bake
          </ActionButton>
          <ActionButton
            size="sm"
            busy={busy.package}
            disabled={!canPackage}
            title={
              canPackage
                ? 'Rebuild the deliverable: manifest.md, textures folder, contact sheet and textured preview.glb.'
                : 'Package becomes available after the bake + coverage check (or run Next).'
            }
            onClick={() =>
              doAction('package', { action: 'package' }, 'Packaging started.')
            }
          >
            Package
          </ActionButton>
          <ActionButton
            size="sm"
            busy={busy.share}
            disabled={!canShare}
            title={
              canShare
                ? 'Export the read-only static HTML report (share/) with the 3D model and textures.'
                : 'Share becomes available after packaging (or run Next).'
            }
            onClick={() => doAction('share', { action: 'share' }, 'Share folder ready.')}
          >
            Share
          </ActionButton>
          <ActionButton
            size="sm"
            variant="ghost"
            onClick={() => navigate('/queue')}
            title="Open the manual Gemini-web fallback queue — used only when the API provider fails, with no paid calls."
          >
            Web queue
          </ActionButton>
        </div>
      </Section>

      {/* ---- art direction ----------------------------------------- */}
      <Section
        title="Art direction"
        actions={
          <ActionButton
            size="sm"
            variant="primary"
            busy={busy.direction}
            disabled={!directionDirty}
            onClick={() =>
              withBusy('direction', () => saveArtDirection(run.id, direction))
            }
          >
            Save
          </ActionButton>
        }
      >
        <label className="visually-hidden" htmlFor="insp-direction">
          Art direction brief
        </label>
        <textarea
          id="insp-direction"
          className="textarea"
          rows={5}
          value={direction}
          placeholder="Describe the look, materials, wear, palette and lighting…"
          onChange={(e) => setDirection(e.target.value)}
        />
        <span className="field-hint">
          Saved with PUT /art_direction; every stage re-reads it.
        </span>
      </Section>

      {/* ---- provider / seed --------------------------------------- */}
      <Section
        title="Provider & seed"
        actions={
          <ActionButton
            size="sm"
            variant="primary"
            busy={busy.settings}
            disabled={!settingsDirty}
            onClick={() =>
              withBusy('settings', () =>
                saveSettings(run.id, {
                  provider,
                  ...(seed ? { seed: Number.isFinite(Number(seed)) ? Number(seed) : seed } : {}),
                  ...(maxCalls && Number.isFinite(Number(maxCalls))
                    ? { max_paid_calls: Number(maxCalls) }
                    : {}),
                }),
              )
            }
          >
            Save
          </ActionButton>
        }
      >
        <div className="field-row">
          <div className="field">
            <label className="field-label" htmlFor="insp-provider">Provider</label>
            <select
              id="insp-provider"
              className="input"
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
            >
              {['opencode', 'gemini', 'web', 'demo'].map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="insp-seed">Seed</label>
            <input
              id="insp-seed"
              className="input"
              inputMode="numeric"
              value={seed}
              placeholder="random"
              onChange={(e) => setSeed(e.target.value)}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="insp-maxcalls" title="Hard cap on paid image calls for this run. Retrying views spends from this budget.">Max paid calls</label>
            <input
              id="insp-maxcalls"
              className="input"
              inputMode="numeric"
              value={maxCalls}
              placeholder="30"
              title={`Paid calls used: ${paidCallsNow ?? '—'}. Raise to allow more retries.`}
              onChange={(e) => setMaxCalls(e.target.value)}
            />
          </div>
        </div>
        <span className="field-hint">
          Budget used: {paidCallsNow ?? '—'} / {maxCallsNow || '—'} paid calls · Provider changes
          after generation may stale outputs.
        </span>
      </Section>

      {/* ---- selected stage ---------------------------------------- */}
      <Section
        title="Selected stage"
        actions={
          slot && (
            <ActionButton size="sm" variant="ghost" onClick={() => selectNode(null)}>
              Clear
            </ActionButton>
          )
        }
      >
        {!slot && !node && (
          <EmptyState
            compact
            icon="⌖"
            title="Nothing selected"
            hint="Click a node in the graph to inspect its parameters, artifacts and cost."
          />
        )}

        {(slot || node) && (
          <div className="node-detail">
            <div className="node-detail-head">
              <span className="ft-glyph" aria-hidden="true">
                {slot?.glyph ?? '⬡'}
              </span>
              <div>
                <strong>{nodeLabel(node, slot?.label ?? selectedNodeId ?? '')}</strong>
                <div className="node-detail-sub">
                  <StatusBadge status={node?.status ?? 'pending'} />
                  {node?.provider && <span className="chip">{node.provider}</span>}
                  {node?.cost != null && (
                    <span className="chip cost">{fmtCost(node.cost) ?? '—'}</span>
                  )}
                </div>
              </div>
            </div>

            {slot && <p className="node-detail-desc">{nodeInfo(slot).detail}</p>}

            {node?.error && (
              <p className="node-error" role="alert">
                {String(node.error)}
              </p>
            )}

            {staleTargets.length > 0 && (
              <div className="stale-note" role="note">
                <strong>Re-running this stage marks stale:</strong>
                <div className="stale-chips">
                  {staleTargets.map((d) => (
                    <span key={d.id} className="chip stale">
                      {d.label}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {node?.params && <ParamsTable params={node.params as Record<string, unknown>} />}

            {(node?.inputs?.length || node?.outputs?.length) && (
              <div className="port-lists">
                <div>
                  <span className="port-label">inputs</span>
                  {normalizeSockets(node?.inputs).map((s) => (
                    <span key={`i-${s.name}`} className="chip port">{s.name} · {s.type}</span>
                  ))}
                  {(node?.inputs?.length ?? 0) === 0 && <span className="muted">none</span>}
                </div>
                <div>
                  <span className="port-label">outputs</span>
                  {normalizeSockets(node?.outputs).map((s) => (
                    <span key={`o-${s.name}`} className="chip port">{s.name} · {s.type}</span>
                  ))}
                  {(node?.outputs?.length ?? 0) === 0 && <span className="muted">none</span>}
                </div>
              </div>
            )}

            {node && normalizeArtifacts(node.artifacts).length > 0 && (
              <div className="node-artifacts">
                <span className="port-label">artifacts</span>
                <div className="node-artifact-row">
                  {normalizeArtifacts(node.artifacts).map((a) => (
                    <a
                      key={a.path + a.label}
                      className="artifact-link"
                      href={nodeArtifactHref(run.id, a.path)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <ArtifactImage
                        runId={run.id}
                        path={a.path}
                        alt={a.label}
                        fallbackText="⨯"
                      />
                      <span>{a.label}</span>
                    </a>
                  ))}
                </div>
              </div>
            )}

            <div className="view-actions">
              <ActionButton
                size="sm"
                busy={busy.retryNode}
                onClick={() =>
                  withBusy('retryNode', () =>
                    runAction(
                      run.id,
                      { action: 'retry', node: node?.id ?? slot?.id, note: `retry ${node?.id ?? slot?.id}` },
                      { successMessage: 'Retry queued.' },
                    ),
                  )
                }
              >
                Retry stage
              </ActionButton>
              <ActionButton
                size="sm"
                busy={busy.lockNode}
                onClick={() =>
                  withBusy('lockNode', () =>
                    runAction(
                      run.id,
                      { action: 'lock', node: node?.id ?? slot?.id, locked: true },
                      { successMessage: 'Stage locked.' },
                    ),
                  )
                }
              >
                Lock stage
              </ActionButton>
            </div>
          </div>
        )}
      </Section>

      {/* ---- views -------------------------------------------------- */}
      <Section
        title={`Views (${views.length})`}
        actions={
          views.length > 0 && (
            <span className="muted">
              {views.filter((v) => String(v.status) === 'needs_review').length} awaiting review
            </span>
          )
        }
      >
        {views.length === 0 ? (
          <EmptyState
            compact
            icon="▤"
            title="No views yet"
            hint="Sequential views appear here once that stage runs."
          />
        ) : (
          <>
            <p className="insp-help">
              One image per camera, generated from its clay guide + look sheet. In the
              Views tab, compare each generated image with its clay reference;{' '}
              <strong>Retry</strong> regenerates only that view, <strong>Reject</strong>{' '}
              excludes it from baking. <strong>Registration</strong> is the silhouette
              check (IoU) between the generated image and the clay guide — not a texture.
            </p>
            <div className="view-list">
              {views.map((v) => (
                <ViewCard
                  key={v.id}
                  run={run}
                  view={v}
                  selected={selectedViewId === v.id}
                  onSelect={() => selectView(selectedViewId === v.id ? null : v.id)}
                />
              ))}
            </div>
          </>
        )}
      </Section>

      {/* ---- provenance -------------------------------------------- */}
      <Section title="Provenance">
        <dl className="kv">
          <div className="kv-row"><dt>run id</dt><dd className="mono">{run.id}</dd></div>
          <div className="kv-row"><dt>provider</dt><dd>{run.provider ?? '—'}</dd></div>
          <div className="kv-row"><dt>created</dt><dd>{fmtTime(run.created_at)}</dd></div>
          <div className="kv-row"><dt>updated</dt><dd>{fmtTime(run.updated_at)}</dd></div>
          <div className="kv-row"><dt>mesh</dt><dd className="mono">{run.mesh_path ?? '—'}</dd></div>
          <div className="kv-row"><dt>references</dt><dd>{(run.references ?? []).length}</dd></div>
        </dl>
      </Section>
    </div>
  );
}

function nodeArtifactHref(runId: string, path: string): string {
  if (/^(https?:|data:|blob:)/i.test(path)) return path;
  return `/api/artifacts/${encodeURIComponent(runId)}/${path
    .replace(/^[\\/]+/g, '')
    .split('/')
    .map(encodeURIComponent)
    .join('/')}`;
}
