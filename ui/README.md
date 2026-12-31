# FastTexture UI

Local-first web workbench for the FastTexture cloud-assisted 3D texturing
pipeline. Vite + React + TypeScript, a React Flow node graph, a real
Three.js GLB viewer, and a small Zustand store. No UI kit, no Next.js, no
Electron, no runtime CDN scripts.

## Requirements

- Node 18+ (built with Node 24)
- The FastTexture backend running somewhere (default `http://127.0.0.1:8000`)

## Develop

```bash
cd ui
npm install
npm run dev          # http://localhost:5173
```

The dev server proxies `/api/*` to the backend. Point it somewhere else with:

```bash
FASTTEXTURE_API=http://127.0.0.1:9000 npm run dev     # bash
$env:FASTTEXTURE_API='http://127.0.0.1:9000'; npm run dev   # powershell
```

## Build

```bash
npm run build        # type-checks with tsc, then bundles to ui/dist
npm run preview      # serve the built bundle locally
```

`dist/` uses relative asset paths (`base: './'`), so it can be dropped on
any static host or served by the backend as-is.

## Screens

| Route | What it does |
|---|---|
| `#/` | Runs dashboard — cards with thumbnail/status/provider/next action/budget, **New run** dialog (mesh + reference uploads, art direction, provider, auto-approve) and a prominent **Launch offline demo** button. |
| `#/run/:id` | Workbench — left run/version rail, center React Flow graph (13 fixed stages), right inspector, bottom preview tabs (3D model, iterations compare, views, UV atlas + map inspector, coverage, logs/provenance). |
| `#/queue` | Manual web queue — one card per pending view: copy prompt, ordered reference thumbnails, Gemini web instructions, inbox/import guidance, explicit **no paid call** label. |
| `#/settings` | Provider configured flags (booleans only — the UI never asks for or shows secrets), bake defaults, workspace/health readout. |
| static share | When `window.__FASTTEXTURE_SHARE__` is true, the app boots into a read-only share report instead (see below). |

## The graph

Exactly 13 controlled stages, no arbitrary/code nodes:

`Intake → Art Direction → Geometry Prep → Coverage Plan → Style Draft →
Sequential Views → Registration → PBR → Geometry Maps → Surface Bake →
Coverage Repair → Package → Share`

Backend `nodes[]` entries are matched onto these slots by id, then label,
then type/keyword. Unmatched backend nodes still render as extra cards
below the pipeline (unwired). Node states: pending / running / needs_review /
failed / stale / locked / done, with typed sockets, thumbnails and per-node
paid cost. Selecting a node fills the inspector and shows which downstream
stages a re-run would mark **stale**.

## Backend contract used

- `GET /api/health`, `GET /api/providers/status`
- `GET /api/runs`, `GET /api/runs/{id}`
- `POST /api/uploads` (multipart, files under the field name **`files`**,
  mesh sent first → `mesh_path`, rest → `reference_paths`)
- `POST /api/runs` with `{name, mesh_path, reference_paths, provider,
  art_direction, auto_approve}`, or `{demo:true, name:'Demo',
  provider:'demo', auto_approve:true}`
- `PUT /api/runs/{id}/art_direction` `{text}`
- `POST /api/runs/{id}/settings` `{provider?, seed?, bake?}`
- `POST /api/runs/{id}/action` `{action, view?, note?, node?, locked?}`
  — `next`, `approve_style`, `retry`, `bake`, `package`, `share`, `lock`,
  `accept_view`, `reject_view`, `web_jobs`, `import_web`
- `GET /api/runs/{id}/events` (SSE; polling covers any failure)
- `GET /api/runs/{id}/web_jobs`
- `GET /api/artifacts/{run_id}/{relative path}`

Optional/absent fields are tolerated everywhere: a missing atlas, coverage,
views, bake versions, costs, logs or `next_action` all degrade to friendly
empty states instead of errors.

### Assumptions (backend can vary, UI copes)

1. **Upload field name** is `files` (repeated); the first file is the mesh.
   Responses shaped as an array, or `{files|uploads|items|results:[...]}`,
   or explicit `{mesh_path, reference_paths}` are all understood.
2. **Per-view notes** travel as `note` on the next action for that view
   (`accept_view`/`reject_view`/`lock`/`retry`) and are kept in
   `localStorage` per run+view; there is no dedicated notes endpoint in the
   contract.
3. **Node-level retry/lock** send `{action:'retry'|'lock', node:<id>}` —
   extra fields are assumed harmless if ignored.
4. **Bake defaults** are stored in the browser and applied with
   `POST /settings {bake:{enabled,resolution,samples,format}}`.
5. Status strings are canonicalized loosely (`queued→pending`,
   `in_progress→running`, `error→failed`, `complete→done`, …).

## Static share mode

Build the app, then create a share folder containing:

```
share/
  index.html          ← built ui/dist/index.html
  assets/…            ← built ui/dist/assets/
  share_data.json
  <artifacts…>        ← GLB, atlas maps, views (paths as referenced)
```

Either set `window.__FASTTEXTURE_SHARE__ = true` before the bundle runs, or
open the page with `?share=1` (or from a `/share/` directory) — `index.html`
sets the flag for you.

`share_data.json` may be a run document itself or `{run, manifest,
coverage, base?, generated_at}`. Any of `base` / `assets_base` /
`share_base` prefixes relative asset paths; otherwise paths are used
relative to the page. The report renders the GLB, atlas + map inspector,
generated-view contact sheet, manifest, coverage and logs with **zero
`/api` calls**, so it works on any static host.

## Accessibility & safety notes

- All user/backend text is rendered through React (no
  `dangerouslySetInnerHTML` anywhere).
- Tabs are a real `tablist` with arrow-key navigation, the graph splitter
  is a keyboard-operable `separator`, dialogs are `role="dialog"`
  `aria-modal`, toasts are `aria-live`, buttons expose `aria-busy`.
- Provider secrets are never requested by or displayed in the browser;
  health JSON redacts credential-looking keys before rendering.

## Layout notes

- ≥1060px: three-column workbench (226px rail / graph+preview / 348px
  inspector) with a draggable, keyboard-adjustable split between graph and
  preview.
- <1060px: panels stack vertically (rail becomes a horizontal strip).
- The graph auto-focuses the first stage that needs attention instead of
  zooming out to an unreadable overview; the minimap and fit controls are
  always available.
