# FastTexture

**Local-first, cloud-assisted multi-view PBR texturing for 3D assets.**

FastTexture turns one UV-mapped mesh plus reference images and concise art direction into a validated PBR texture set. It uses cloud image generation only where it adds value, then performs registration, visibility, projection, confidence blending, coverage analysis, packaging and sharing deterministically on your machine.

No local AI model installation is required. A fully offline **synthetic demo provider** is included so the complete product can be evaluated without credentials or credits.

![FastTexture workbench](docs/img/workbench.png)

## What it does

- Orthographic clay views, camera data, material-ID guides and initial coverage.
- Style draft with two informative views before spending on a full view set.
- Sequential view generation using Nano Banana 3 through Gemini or OpenCode.
- Generated-view registration and geometric acceptance before PBR or projection.
- Hosted PBR inference (fal PATINA) with per-channel deterministic fallbacks.
- UV baking with z-buffer visibility, frontality/edge/registration confidence, outlier rejection and appropriate blending.
- Free re-bakes from saved surface packets—no additional cloud calls.
- Coverage-aware targeted repair, extrapolation reporting and manifest provenance.
- A local web workbench with a node graph, prompt inspector, image/map panels and a real 3D textured viewer.
- Sanitized static share bundles for GitHub Pages or ZIP sharing.

## Quick start

Requirements: Python 3.11+; Node 20+ only when rebuilding the frontend.

```powershell
git clone https://github.com/luk4m4repo/FastTexture.git
cd FastTexture
uv venv
uv pip install -e ".[dev]"
uv run pytest
```

Build the web UI:

```powershell
cd ui
npm ci
npm run build
cd ..
```

Run the complete offline demo and open the workbench:

```powershell
uv run fasttexture demo
uv run fasttexture ui
```

Open the printed local URL (default `http://127.0.0.1:8765`). The demo creates a small sample asset, generates synthetic views, derives PBR fallbacks, projects an atlas, validates it, writes a manifest, exports a GLB and creates a share bundle—without network calls.

The demo provider is **not AI** and exists to make the pipeline testable and the UI immediately understandable.

## Configure API keys

FastTexture reads keys from process environment variables or local `.env` files. The easiest persistent setup is:

```powershell
Copy-Item .env.example "$HOME\.fasttexture\.env"
notepad "$HOME\.fasttexture\.env"
```

Fill only the providers you use:

```dotenv
OPENCODE_API_KEY=...
GEMINI_API_KEY=...
FAL_KEY=...
```

You can also place `.env` in the directory where you launch FastTexture, or set real Windows environment variables. Precedence is: existing shell/process env → launch-directory `.env` → workspace `.env` → `~/.fasttexture/.env`. `.env` is git-ignored. The web UI's **Settings → Integrations & local settings** section can also save the Blender executable path and write-only API keys directly to the workspace `.env`; the server never returns or displays existing key values. An optional **Restart FastTexture** button gracefully relaunches the server and reconnects the page.

The generated/working data lives under `~/.fasttexture` by default (`runs/`, uploads, inbox), or `FASTTEXTURE_WORKSPACE` if set.

## A real run

FastTexture currently supports UV-mapped **OBJ** directly. FBX conversion is available when `FASTTEXTURE_BLENDER` points to a Blender executable.

1. Start the UI: `fasttexture ui`.
2. Choose **New Run**.
3. Upload the mesh and one or more reference images.
4. Describe the desired materials, markings, palette and finish in `art_direction.md`.
5. Select a provider and budget, then press **Next**.
6. Review the two-view style draft before allowing the remaining views.
7. Inspect registration, generated views, PBR fallbacks, atlas confidence and coverage.
8. Re-bake for free after changing blend settings, or retry only the views that need work.
9. Package and export the static share bundle.

The same operations are available through the CLI:

```powershell
fasttexture new --mesh path\to\mesh.obj --refs ref1.png ref2.png --provider opencode
fasttexture status <run-id>
fasttexture next <run-id>
fasttexture bake <run-id>
fasttexture retry <run-id> --view back_left --note "less rust, keep 07 exactly"
fasttexture package <run-id>
fasttexture share <run-id>
```

Every run contains `RUN.md`, which states its current status and the exact next action.

## Providers

| Provider | Purpose | Configuration |
|---|---|---|
| `opencode` | Nano Banana 3 image generation through OpenCode | `OPENCODE_API_KEY`; uses OpenCode balance |
| `gemini` | Nano Banana 3 through direct Gemini API | `GEMINI_API_KEY` and applicable Gemini billing/credits |
| `web` | Operator-assisted Gemini web | No key and no paid API calls; jobs are prepared for you |
| `fal_patina` | Hosted image-to-PBR inference | `FAL_KEY` |
| `derived` | Deterministic PBR fallback | No credentials; always available |
| `demo` | Offline synthetic test images | No credentials; explicitly not AI |

Provider, model, prompt/reference hashes, seed, timestamp, errors and cost/provenance are recorded. Failed PBR calls fall back **per channel** instead of invalidating the whole run.

See [docs/providers.md](docs/providers.md) for setup and [docs/manual-web-mode.md](docs/manual-web-mode.md) for the no-API workflow.

## Web workbench

- **Dashboard:** run cards, status, provider, budget and next action.
- **Node graph:** Intake → Geometry/Style → Views → PBR → Bake → Coverage → Package/Share.
- **Inspector:** art direction, per-view prompt notes, provider/seed, locks, retry, approve and bake controls.
- **Preview:** 3D textured GLB, generated/clay comparisons, UV atlas, individual maps, coverage and logs.
- **Manual Web Queue:** copyable prompts, ordered references, download inbox and import validation.
- **Settings:** provider availability and bake defaults; never secret values.

The graph has a controlled topology. Editing a node marks only its downstream branch stale. There is no arbitrary executable node system.

## Static sharing

`fasttexture share <run-id>` writes a sanitized `share/` bundle with:

- a static run report and 3D/map viewer;
- textured GLB and texture images;
- generated-view contact sheets and coverage;
- sanitized run metadata and manifest.

Host it on any static site, including GitHub Pages. For a local ZIP recipient, run the included `serve.py` or `python -m http.server` inside the extracted folder. No API keys, absolute private paths or private configuration are exported.

![FastTexture static share report](docs/img/share-report.png)

## Architecture

```text
FastAPI / CLI
      │
Run controller — typed state, budgets, idempotency, dependencies
      │
Geometry engine → view packets → image providers → registration
      │                                      │
      │                                      ▼
      │                              PBR providers + fallbacks
      │                                      │
      ▼                                      ▼
Coverage solver                      Surface-packet baker
      │                                      │
      └──────────────► validation / GLB / manifest / static share
```

Read [docs/architecture.md](docs/architecture.md), [docs/run-format.md](docs/run-format.md) and [docs/threat-model.md](docs/threat-model.md).

## Security and privacy

FastTexture binds to `127.0.0.1` by default and is not a multi-tenant hosted service. API keys remain server-side. File access is workspace-jailed; uploads are limited; arbitrary code/shell/URL execution is not exposed. Paid calls are idempotent and budget-limited. Share exports are sanitized.

Cloud providers receive the rendered views/reference images needed for the selected operation. Choose providers appropriate for your assets and review their data terms.

See `SECURITY.md` before deployment or contribution.

## Current limitations

- Direct geometry input is OBJ with UVs; FBX requires a configured Blender executable.
- Generated-view consistency is guided and checked, not mathematically guaranteed.
- Neural PBR is an estimate; geometry-derived channels and per-channel fallbacks are preferred where more truthful.
- Large-atlas baking is CPU/memory intensive. Start at 512–1024, then increase resolution after the look is approved.
- Manual web mode deliberately does not automate login, CAPTCHA or browser scraping.
- The node graph is a controlled pipeline editor, not a general visual-programming environment.

## License

Apache-2.0. See [LICENSE](LICENSE). No StableGen source code is included.
