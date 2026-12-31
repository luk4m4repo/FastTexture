# FastTexture - Implementation Plan

**Status:** approved architecture, pre-implementation
**Purpose:** scope lock for implementation and later open-source release
**Project name:** FastTexture

This document is the implementation contract. If a task is not listed here, it is not part of the initial release. Changes to providers, scope, security boundaries, UI stack, or public sharing behavior require explicit operator approval first.

---

## 1. Product goal

A local-first, cloud-assisted tool that turns **one 3D mesh plus reference images and art direction** into a validated PBR texture set, with:

- Nano Banana 3 for generated views;
- cloud-hosted PBR inference where useful;
- deterministic local geometry, projection, baking and validation;
- fast, inexpensive iteration and re-baking;
- a complete, lightweight web workbench with a node graph and 3D preview;
- immutable runs that are easy to resume, understand and share.

### Principles

1. **Cloud for inference, local for truth.** No local AI models are required. Geometry, visibility, projection, confidence, QA and packaging are deterministic.
2. **Never silently spend money.** Budgets, idempotent jobs and explicit provider selection are mandatory.
3. **No unconditional trust in generated output.** Registration and validation happen before PBR and projection.
4. **Iteration must not mean regeneration.** Re-baking, blend changes, and reviewing existing artifacts are free.
5. **One obvious next action.** The tool must remain understandable months later.
6. **Local-first and private by default.** Sharing happens through explicit static export, not by exposing the local app.
7. **No StableGen code.** Implement the agreed ideas independently; do not copy GPL-licensed implementation code.

---

## 2. Frozen scope and non-goals

### Included in the initial release

- One mesh per run, with UVs and one or more reference images.
- Human-editable art direction, material decisions and budgets.
- Orthographic clay/view packets and coverage-aware camera planning.
- Draft-first style approval, then sequential overlapping view generation.
- Generated-view registration and geometric acceptance checks.
- Per-view cloud PBR with per-channel policy and deterministic fallbacks.
- Confidence-aware UV baking with outlier rejection and seam controls.
- Coverage reporting and targeted repair views.
- Repeatable free re-bakes from saved artifacts.
- Preview, validation, manifest, packaging and run archive.
- Web UI: run dashboard, node graph, inspector, images, atlas/maps, 3D viewer, logs, iteration comparison, manual web queue.
- Static share bundle for a completed run.
- CLI for every core operation; the UI calls the same backend actions.

### Explicitly excluded unless separately approved

- Local diffusion/PBR model installation or GPU inference.
- Unattended Gemini-web login, browser scraping, CAPTCHA handling or cookie automation.
- OpenRouter as a required provider. It may be added later as an optional adapter.
- Mesh generation, rigging, animation, low-poly generation or scene-wide batch production.
- Arbitrary user-authored node types, arbitrary Python execution, or a general-purpose visual scripting engine.
- Public multi-user hosted service in the initial release.
- Electron or another heavyweight desktop shell.
- A database server, Redis, Celery, Docker requirement, or mandatory account system.

---

## 3. Provider contract

### Image generation

| Mode | Backend | Rule |
|---|---|---|
| `gemini` | Direct Gemini API, Nano Banana 3 | Preferred when a paid key and credits are available |
| `opencode` | OpenCode image generation, `opencode/gemini-nano-banana-3` | Current working backend; uses OpenCode balance |
| `web` | Operator-assisted Gemini web | No paid calls; produces manual jobs and pauses |
| `auto` | Gemini â†’ OpenCode â†’ web | Every fallback is logged; no silent upgrade from free/manual to paid |

For the current period, `opencode` is the default. `auto` or `gemini` can be selected when direct-Gemini credits return.

### PBR inference

- Initial candidate: hosted **fal PATINA** for image-to-PBR maps.
- Alternatives behind the same interface: hosted Marigold/other PBR inference.
- Deterministic per-channel fallback remains available at all times.
- PBR is evaluated on two representative views before becoming the default for a full run.

### Provider rules

- Provider adapters expose a small typed interface; pipeline logic never contains provider-specific HTTP code.
- Secrets come from server environment/configuration, never the browser or run manifest.
- Provider, model, seed, prompt hash, references hash, timestamps, errors and costs are recorded per call.
- Cloud output is immutable once accepted; a retry creates a new artifact version.
- Cloud models are not assumed bit-reproducible, even with a seed.

---

## 4. System architecture

```text
                     ART DIRECTION + MESH + REFERENCES
                                   â”‚
                                   â–¼
                       LOCAL GEOMETRY ENGINE
          clay / depth / material IDs / camera / visibility
          initial coverage / geometry AO and useful mesh maps
                                   â”‚
                             VIEW PACKETS
                                   â”‚
                                   â–¼
                       IMAGE PROVIDER ADAPTER
          style sheet + current guide + best overlapping views
                                   â”‚
                 registration + geometry/consistency checks
                                   â”‚
                                   â–¼
                        PBR PROVIDER ADAPTER
        albedo / shading / roughness / metallic / uncertainty
        per-channel fallback + material-region normalization
                                   â”‚
                           SURFACE PACKETS
                                   â”‚
                                   â–¼
                    DETERMINISTIC SURFACE BAKER
       visibility + confidence + outlier rejection + seam controls
       BaseColor / Roughness / Metallic / Normal / AO / Emissive
                                   â”‚
                     insufficient exterior coverage?
                          â”‚                 â”‚
                          â–¼                 â”‚
                 targeted extra views â”€â”€â”€â”€â”€â”€â”˜
                          â”‚
                          â–¼
             QA / PREVIEW / PACKAGE / STATIC SHARE EXPORT
```

### Components

1. **Run controller**
   - Owns the run state machine, budgets, task dependencies, locks and resume.
   - Executes only registered, typed actions; no arbitrary code execution.
   - Guarantees that repeated execution does not duplicate completed paid calls.

2. **Geometry engine**
   - Reuses and extends `render_views.py` and mesh/UV utilities.
   - Produces clay views, camera data, depth/material-ID guides and visibility data.
   - Computes useful geometry AO/cavity and high/low-poly normal data only when meaningful.

3. **Image provider adapters**
   - Gemini direct, OpenCode and manual-web implementations.
   - Return images plus provenance; no pipeline decisions inside adapters.

4. **PBR provider adapters**
   - Hosted PBR plus deterministic per-channel fallback.
   - PBR runs only on registered, accepted views.

5. **Surface baker**
   - Extends `project_views.py` into a multi-channel surface-packet baker.
   - Uses shared per-texel confidence, robust outlier rejection and channel-appropriate blending.
   - Saves everything needed for free re-bakes.

6. **Coverage solver**
   - Computes observed, uncovered-exterior and sealed/unknown regions.
   - Proposes targeted cameras, subject to budget approval.

7. **Package/share engine**
   - Reuses validation, naming, manifest and archive conventions.
   - Produces textured GLB previews and a standalone static run report.

---

## 5. Run lifecycle

```text
01 INTAKE
   mesh + references + short art_direction.md

02 FREE PREP
   mesh/UV checks, clay views, depth, material IDs,
   initial coverage and proposed camera set

03 STYLE DRAFT
   one style call + two cheap, informative views
   small projected preview

   OPERATOR STYLE GATE
   edit art direction or approve the look

04 VIEW PRODUCTION
   sequential overlapping views
   register â†’ geometry checks â†’ consistency checks

05 PBR PRODUCTION
   cloud PBR on accepted views only
   geometry AO/cavity where appropriate
   per-channel fallback when inference is poor

06 DETERMINISTIC BAKE
   confidence + outlier rejection + seam handling
   free to repeat with changed parameters

07 COVERAGE GATE
   targeted extra views, or explicit acceptance of extrapolation

08 PREVIEW / PACKAGE / SHARE
```

### Art-direction and iteration rules

- The style draft uses two high-information views, not simply the first two cameras.
- Approved views can be locked.
- Retrying one view invalidates only its PBR and downstream bake.
- Blend or bake-setting changes invalidate only the bake and are free.
- Editing art direction shows which artifacts will become stale before regeneration.
- No downstream step runs against stale inputs without an explicit override.

---

## 6. Data contracts

The backend, CLI and UI all use the same versioned artifacts.

### `run.json`

- schema version, run ID, asset and current state;
- provider selection and availability;
- budgets, spent calls and estimated remaining calls;
- node/task states: pending, running, needs_review, failed, stale, locked, done;
- artifact hashes and dependencies;
- error and fallback history.

### `view_packet.json`

- camera transform, projection, resolution and aspect ratio;
- clay/depth/normal/material-ID/position guides;
- visible-surface and coverage data;
- design-contract references and deterministic generation settings.

### `surface_packet.json`

- accepted source image and registration result;
- albedo/shading/roughness/metallic/uncertainty outputs where available;
- per-channel source and fallback provenance;
- source-image, guide and PBR content hashes.

### `bake_recipe.json`

- UV and output settings;
- confidence weights and facing power;
- outlier, seam, dilation and fill parameters;
- source packet hashes and bake version.

### `coverage_report.json`

- observed-view count per surface and per UV texel;
- uncovered exterior, sealed/unknown and extrapolated regions;
- proposed repair cameras and whether they were approved.

### `manifest.md`

- final files, resolution, UDIM, color spaces and normal convention;
- per-map provenance: generated, PBR cloud, geometry, derived, prior or fill;
- preview, validation and share-bundle references.

### Run folder

```text
runs/<asset>/
  RUN.md                 # current status and exact next action
  art_direction.md       # short editable creative direction
  run.json
  refs/
  view_packets/
  generated_views/       # immutable provider output + provenance
  pbr_packets/
  bake/
  previews/
  web_jobs/
  package/
  share/
```

---

## 7. Generated-view acceptance and registration

Every generated view passes through:

1. aspect-ratio and resolution normalization;
2. silhouette-based crop/pad and small scale/translation registration;
3. rejection if pose or geometry differs beyond tolerance;
4. material/decal-region checks;
5. overlap comparison with already accepted neighboring views;
6. only then PBR inference and projection.

A generated view that moves or deforms the object is never allowed to reach the baker.

Reference inputs stay focused: design contract, current guide, style sheet and the best one or two overlapping accepted views. Long conversation history is not a consistency mechanism.

---

## 8. PBR channel policy

| Channel | Preferred source | Fallback |
|---|---|---|
| BaseColor | Original generated art with conservative low-frequency delighting | Full predicted albedo if demonstrably better; otherwise original view |
| Roughness | Cloud PBR normalized per material region | Material-prior range or existing derived map |
| Metallic | Cloud PBR constrained by material type | Explicit material prior |
| Normal | Useful high/low-poly detail or optional cloud microdetail | Smooth mesh normal/current heuristic |
| AO | Geometry raycast/bake | Existing derived AO |
| Height | Only when displacement is actually required | Omit rather than infer from color |
| Emissive | Explicit art direction or source-image mask | Black |

### Additional rules

- `preserve_art` is the default albedo mode for decals and markings.
- `delight_full` is used only after comparison shows a clear benefit.
- Roughness and metallic values are normalized robustly across views by material region.
- Geometry-derived channels are preferred wherever they are more truthful than image inference.
- A failed PBR response never blocks a run; it produces a visible per-channel fallback warning.

---

## 9. Projection quality controls

For each UV texel and view, confidence combines:

- z-buffer visibility;
- frontality;
- projected footprint/texel density;
- depth-edge and frame-edge confidence;
- registration confidence;
- cross-view color consistency;
- PBR uncertainty when supplied.

The baker then:

1. rejects outlier views before blending;
2. uses robust weighted estimates for roughness/metallic/data channels;
3. uses low-frequency seam blending only for BaseColor;
4. takes high-frequency decals from the best-confidence view;
5. transforms normals to the correct tangent frame and renormalizes;
6. records provenance and confidence per output;
7. permits unlimited free re-bakes from the saved recipe.

---

## 10. Web UI proposal

### Recommended stack

**Backend:** Python + FastAPI, serving both API and built frontend
**Frontend:** Vite + React + TypeScript
**Node graph:** React Flow
**3D:** Three.js with GLTFLoader and OrbitControls
**State:** small client store (for example Zustand) plus REST and Server-Sent Events
**Production packaging:** FastAPI serves `ui/dist`; no Electron, Next.js, database server or mandatory Docker

Why this stack:

- FastAPI keeps the existing Python pipeline and tools intact.
- React Flow provides the ComfyUI-like graph without building graph interactions from scratch.
- Three.js displays real GLB PBR materials and supports per-map inspection.
- The production UI is static and lightweight; end users do not need Node installed.
- SSE is sufficient for progress/logs without adding WebSocket infrastructure.

### Main screens

#### A. Runs dashboard

- asset/run cards with current step, thumbnail, provider and budget status;
- New Run, Resume, Open, Duplicate and Archive actions;
- clear failed/needs-review/completed states.

#### B. Workbench

```text
â”Œ Run/history â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ Node graph â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬ Inspector â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
â”‚ iterations   â”‚ Intake â†’ Prep â†’ Style â†’ Views      â”‚ selected node      â”‚
â”‚ locks        â”‚                  â””â†’ PBR â†’ Bake     â”‚ prompt/references  â”‚
â”‚ compare      â”‚                        â””â†’ Package  â”‚ seed/provider      â”‚
â”‚              â”‚                                    â”‚ retry/lock/run     â”‚
â”œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”´â”€â”€â”€â”€â”€â”€â”€â”€ Preview workspace â”€â”€â”€â”€â”€â”€â”€â”€â”€â”´â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¤
â”‚ 3D | textured 3D | generated views | UV atlas | maps | coverage | logs â”‚
â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
```

#### C. Manual web queue

- one card per pending view;
- prompt with copy button;
- ordered reference images;
- upload/paste instructions for Gemini web;
- download inbox and import/validation result;
- explicit indication that no paid API call will be made.

#### D. Settings

- provider availability and probe status, never secret values;
- budget defaults and output conventions;
- workspace path and sharing/export settings.

### Node graph behavior

The graph looks flexible but has a controlled topology. The initial release does not execute arbitrary user-authored nodes.

Node types:

- Intake
- Art Direction
- Geometry/View Prep
- Coverage Plan
- Style Draft
- Sequential Views
- Registration/Acceptance
- PBR
- Geometry Maps
- Surface Bake
- Coverage Repair
- Package
- Share

Each node shows:

- thumbnail or artifact icon;
- pending/running/needs-review/failed/stale/locked/done state;
- paid-call count where applicable;
- typed inputs/outputs;
- click-to-inspect parameters and artifacts.

Editing a node marks only its downstream branch stale. Execution starts only after the user presses Run/Next and budget checks pass.

### Inspector and prompt editing

- art-direction text and per-material settings;
- per-view prompt additions, reference order, provider, seed and resolution;
- lock, retry-with-note, duplicate and regenerate actions;
- PBR channel source/fallback selection;
- bake weights, outlier threshold, seam settings and fill policy.

### Preview workspace

1. **3D model:** clay, textured, wireframe and UV-checker modes.
2. **Textured iterations:** side-by-side or wipe comparison between bake versions.
3. **Generated views:** clay/generated overlay, registration outline and acceptance reason.
4. **UV atlas:** each map at full resolution with color-space labels.
5. **Map inspection:** BaseColor/Roughness/Metallic/Normal/AO/Emissive, plus provenance.
6. **Coverage:** observed-view count, confidence, uncovered and extrapolated regions.
7. **Logs/provenance:** prompts, providers, seeds, errors, fallbacks and call cost.

### 3D preview format

- Backend exports a `preview.glb` for each bake version.
- Three.js loads GLB with correct PBR/color-space handling.
- Viewer supports environment intensity/rotation, camera bookmarks, view-aligned cameras and material/map toggles.
- Dense assets and textures load lazily; compression is optional later, not a first-release dependency.

### Sharing

Sharing is an **export**, not exposure of the local application.

Each completed run can produce:

```text
share/<run>/
  index.html            # static run report and 3D/map viewer
  assets/viewer.js/css
  assets/preview.glb
  assets/textures/*
  assets/views/*
  run.json              # sanitized, no secrets or local absolute paths
  manifest.md
  previews/
```

- Works on a static host such as GitHub Pages.
- A ZIP can be shared and viewed with a tiny included local-server instruction/script.
- No API keys, provider credentials, private filesystem paths or raw private configuration are exported.
- A lightweight HTML-only contact-sheet report is also generated for people who do not need the interactive viewer.

---

## 11. Security architecture

### Local service boundary

- Bind to `127.0.0.1` by default; changing host requires an explicit option and warning.
- Same-origin API; no permissive CORS.
- A per-launch access token is required for state-changing API calls.
- No provider key is ever returned to the browser or written into logs/artifacts.
- Progress uses SSE from the same origin.

### API and execution

- Pydantic/typed schemas for every request; allowlisted actions only.
- No API endpoint executes Python, shell commands or arbitrary node code.
- No arbitrary URL fetching: prevents SSRF through references or remote artifacts.
- File reads/writes are jailed to the configured workspace/run roots with canonical-path checks.
- Uploads have type/size limits and sanitized filenames.
- Mesh conversion runs through fixed headless-tool invocations with argument arrays, timeouts and controlled environment.
- Paid endpoints have budget checks and action-level confirmation.
- Provider failures are redacted before being shown in UI logs.

### Web and export safety

- Prompts, logs and filenames are escaped; no raw HTML injection.
- Production frontend uses a restrictive Content Security Policy and bundled dependencies, not runtime CDN scripts.
- Static share bundles contain sanitized manifests and relative paths only.
- ZIP generation rejects traversal paths and enforces size limits.
- Provider uploads use their official upload/base64 mechanisms; never open a public tunnel to the local filesystem.

### Supply chain and repository hygiene

- Pinned backend/frontend dependencies and lockfiles.
- CI: unit/integration tests, frontend build, pip-audit, npm audit, CodeQL and secret scanning.
- Pre-commit secret detection; `.env` and private runs are ignored from the first commit.
- `.env.example` documents variable names only.
- `SECURITY.md` documents the threat model and reporting route.
- No real keys, personal absolute paths, private reference art or proprietary meshes in git.
- Sample assets must be rights-cleared and documented.
- Publish from a clean repository/history only after a final secret audit.

### Data/privacy disclosure

README clearly states that selected meshes, rendered views and reference images may be sent to the enabled cloud providers. Provider choice and per-call provenance are visible to the operator.

---

## 12. Repository structure

```text
fasttexture/
  README.md
  LICENSE
  SECURITY.md
  CONTRIBUTING.md
  pyproject.toml
  package-lock.json / ui lockfile
  .env.example
  .gitignore
  src/fasttexture/
    cli.py
    api/
    core/                 # schemas, state machine, hashes, dependencies
    geometry/
    bake/
    coverage/
    packaging/
    providers/
      image/gemini.py
      image/opencode.py
      image/web_manual.py
      pbr/fal_patina.py
      pbr/derived.py
  ui/
    src/graph/
    src/viewer/
    src/panels/
    src/api/
  share_template/
  examples/              # small rights-cleared example only
  tests/
    unit/
    integration/
    e2e/
  .github/workflows/
  docs/
    architecture.md
    providers.md
    manual-web-mode.md
    run-format.md
    threat-model.md
```

Recommended license for original code: **Apache-2.0**, pending operator confirmation. No StableGen source is copied.

---

## 13. Milestones and acceptance gates

### M0 â€” Contracts and repository scaffold

Deliver:

- typed run/view/surface/bake/coverage schemas;
- run folder and state-machine skeleton;
- clean repository scaffold, ignore rules, CI and threat model.

Gate: a dummy run can advance, pause and resume without providers.

### M1 â€” Provider and idempotency slice

Deliver:

- OpenCode image adapter;
- Gemini adapter behind the same interface;
- manual-web queue and importer;
- content-hash job cache, budget enforcement and fallback provenance.

Gate:

- repeated calls never duplicate a paid job;
- quota failure falls back correctly;
- web-only mode performs zero paid calls.

### M2 â€” Geometry and draft vertical slice

Deliver:

- mesh/reference intake and free view packets;
- two-view style draft, projected preview and operator gate;
- registration and geometric acceptance checks.

Gate: a shifted/deformed generated view is rejected before any PBR call.

### M3 â€” PBR slice and channel fallback

Deliver:

- hosted PBR adapter;
- two-view A/B comparison;
- per-channel policy, material normalization and fallback provenance.

Gate: malformed/missing PBR output does not destroy or silently invalidate a run.

### M4 â€” Confidence baker and free iteration

Deliver:

- multi-channel confidence bake;
- outlier rejection and appropriate seam handling;
- `bake_recipe.json`, cache and version comparison.

Gate: changing blend settings produces a new atlas with zero cloud calls.

### M5 â€” Coverage and packaging

Deliver:

- coverage solver and targeted repair proposals;
- final preview, validation, manifest and archive;
- sanitized static share bundle.

Gate: coverage failures identify the affected surface and proposed next view; the share bundle contains no secrets or local absolute paths.

### M6 â€” Web workbench

Deliver:

- dashboard, node graph, inspector and preview workspace;
- 3D textured viewer and iteration comparison;
- manual-web queue UI;
- all actions routed through the same backend controller as CLI.

Gate: a complete run can be performed in the UI without opening run folders or editing internal JSON.

### M7 â€” Hardening and public release

Deliver:

- complete test matrix and CI;
- quickstart, architecture, provider/cost, manual-web, run-format and security docs;
- rights-cleared example and screenshots/GIF;
- dependency, secret and license audit;
- tagged release and sanitized static example share.

Gate: explicit operator approval of repository name, license, example assets and public visibility before publishing.

---

## 14. Required test matrix

- Repeating `next` does not duplicate paid calls.
- Gemini quota failure falls back to OpenCode and is logged.
- Manual web mode produces jobs and performs zero paid calls.
- A shifted/deformed view is rejected before PBR.
- Invalid PBR output triggers per-channel fallback without losing the run.
- Re-bake with new settings uses zero cloud calls.
- A crash during PBR resumes at the exact unfinished view.
- Retrying one locked/unlocked view invalidates only the correct branch.
- Coverage failure identifies the surface and proposed camera.
- Path traversal, oversized upload and arbitrary-URL requests are rejected.
- Browser cannot read provider secrets or arbitrary local files.
- Static share export has no secrets, absolute local paths or executable remote content.
- Final preview demonstrates preserved decals and material regions.

---

## 15. Change control

The following require a new explicit decision, not silent implementation drift:

- adding another provider or billing relationship;
- enabling any local model inference;
- automating Gemini web beyond the manual-job workflow;
- making the app reachable beyond loopback or adding multi-user hosting;
- changing the fixed node topology into arbitrary executable graphs;
- adding mesh generation, rigging, animation or unrelated asset features;
- changing the frontend/backend stack;
- publishing the repository or any user assets publicly.
