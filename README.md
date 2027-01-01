# FastTexture

**Local-first, cloud-assisted multi-view PBR texturing for 3D assets.**

FastTexture turns a UV-mapped mesh plus reference images and concise art direction into a validated PBR texture set. Cloud image generation is used only where it adds value; registration, confidence-weighted projection, baking, packaging and sharing run deterministically on your machine.

No local AI model installation is required. A complete **offline demo** is bundled (the Spaceship sample: mesh + latest look sheet + latest views, no API keys, no network calls).

![FastTexture workbench](docs/img/workbench.png)

## What it does

- **Native mesh import (no Blender needed):** OBJ, FBX, GLB/GLTF, STL, PLY and USD/USDA/USDC/USDZ via Assimp + OpenUSD; STL/UV-less meshes get an automatic xatlas UV atlas. Blender remains an optional fallback for exotic formats.
- **Intake & preparation:** automatic camera plan, shared-scale clay guides, material-ID/depth/normal guides, clay 3D preview.
- **Style look sheet:** one generated turnaround sheet defines palette/materials; it is attached to every view prompt as a look reference.
- **All views in one batch:** each view is generated from its clay guide (first, authoritative image), the matching style-sheet panel, and overlapping accepted views. Review the whole set and accept / reject / retry any view.
- **Registration & acceptance:** flood-fill silhouette extraction (dark hull paint is not mistaken for background), per-axis framing fit, IoU scoring and red/green overlays. Accepted views show a green card border, rejected red.
- **PBR providers:** `derived` (free local heuristics), `image` (the same OpenCode/Gemini provider as the views generates a 2×2 roughness/metallic/AO/normal map sheet per view), or `fal` (hosted PATINA). Missing channels fall back per channel to `derived`.
- **PBR Acceptance step:** cloud PBR maps (image/fal) are reviewed per view before baking — Accept, Reject → derived, Retry PBR, or Accept all. Derived maps pass automatically.
- **Confidence-aware bake:** z-buffer visibility, frontality/edge/footprint weighting, outlier rejection, per-texel best-view detail, correct per-channel resolution sampling, normal-map reconstruction, geometry-AO sanity check. Free and repeatable.
- **Map remap in 3D:** live-remap roughness/metallic ranges, normal/AO strength, basecolor brightness/contrast directly in the 3D preview, then apply into the baked maps.
- **Gallery:** every image in the run (look sheet, all view iterations, registration overlays, clay/guide maps, PBR maps, bake versions, package textures, references) with search, category/view/version filters, current-only toggle, sorting and fullscreen ←/→ viewer.
- **Iterations compare:** latest preview side-by-side in 3D with any earlier bake version (`package/preview_v<N>.glb`).
- **Packaging & sharing:** self-contained textured `preview.glb`, texture maps, manifest, contact sheet and sanitized static HTML share bundle.
- **Workbench:** node graph with hover explanations, context-only stage inspector, live SSE log/latency banner, run management (create/delete), movable workspace folder, key/Blender settings with graceful restart.

## Quick start

Requirements: Python 3.12+ recommended (3.11 works with the optional Blender fallback for FBX/GLB); Node 20+ only when rebuilding the frontend.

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

Run the offline demo and open the workbench:

```powershell
uv run fasttexture demo
uv run fasttexture ui
```

Open `http://127.0.0.1:8765`. The CLI demo runs the whole 14-stage pipeline offline on the bundled Spaceship sample (around a minute, zero paid calls). The UI **Runs → Launch offline demo** button creates the same bundled Spaceship demo run for step-by-step inspection. `fasttexture demo --sample synthetic` runs a tiny synthetic sphere instead (used by automated tests).

The offline demo replays bundled latest images from the Spaceship sample (mesh, art direction, latest look sheet and one latest image per view — no iteration history). The `demo` provider is explicitly offline; provenance records the images as bundled/pre-generated, never paid.

## Configure API keys

FastTexture reads keys from process environment variables or local `.env` files. The intended persistent location is `~/.fasttexture/.env`:

```powershell
Copy-Item .env.example "$HOME\.fasttexture\.env"
notepad "$HOME\.fasttexture\.env"
```

```dotenv
OPENCODE_API_KEY=...
GEMINI_API_KEY=...
FAL_KEY=...
```

Or use **Settings → Integrations & local settings** in the web UI to save the Blender executable path and API keys (write-only; existing values are never sent back) and **Restart FastTexture** to reload. Precedence: explicit `FASTTEXTURE_ENV_FILE`, launch-directory `.env`, `FASTTEXTURE_HOME/.env` (default `~/.fasttexture/.env`), then process environment.

## Workspace folder

Runs, uploads and inbox live under the **workspace** folder — default `~/.fasttexture`, overridable with `FASTTEXTURE_WORKSPACE` (which also locks the UI field).

**Settings → Workspace folder** shows the current/default folder and lets you change it to any absolute, writable folder (e.g. `D:\FastTextureRuns`). Saving can copy existing `runs`, `uploads` and `inbox` to the new location; nothing is deleted from the old folder. App configuration and keys stay in the control home (`~/.fasttexture` or `FASTTEXTURE_HOME`) so moving runs never loses credentials. Changes apply immediately without restart.

## A real run

1. **New run:** upload a mesh (OBJ, FBX, GLB/GLTF, STL, USD/USDA/USDC/USDZ — no Blender required), reference images and art direction. Pick image provider, PBR provider and budget. The mesh can be replaced later from the Intake node.
2. **Next — Prepare geometry:** clay guides, cameras and 3D clay preview (free).
3. **Next — Generate look sheet:** one image defining palette/materials. Inspect it; scenes can be regenerated by retrying.
4. **Next — Generate all views:** every view generated in one batch with live log streaming. Review the set in **Views** / **Gallery**: Retry regenerates a single view immediately, Reject excludes it, Accept keeps it; Registration overlays show silhouette alignment. **Retry all views** redoes the whole set.
5. **Next — Compute PBR:** `derived` (free), `image` (one extra image call per view, 2×2 map sheet) or `fal` (PATINA).
6. **PBR Acceptance:** review cloud PBR thumbnails per view; accept/reject(→derived)/retry; Accept all; then Next.
7. **Next — Bake:** 1024² atlas by default, free and repeatable. Tune maps live in **3D model → Map remap**, then **Apply & re-bake maps**.
8. **Next — Coverage → Package → Share:** exports `package/preview.glb`, per-version `preview_v<N>.glb`, `package/textures/*.png`, `manifest.md`, contact sheet, and a sanitized static `share/` report.
9. Use **Iterations** to compare latest vs any earlier bake version in 3D, and **Gallery** to browse every image artifact with filters.

Final exports live in the run folder:

```text
<workspace>/runs/<run-id>/
  package/preview.glb                 self-contained textured model
  package/textures/<asset>_*.png      BaseColor, Normal (OpenGL +Y), Roughness, Metallic, AO
  package/manifest.md                 provenance, budget, atlas stats
  share/index.html                    read-only static report (open directly or python serve.py)
```

![FastTexture static share report](docs/img/share-report.png)

Equivalent CLI: `fasttexture new`, `next`, `retry --view`, `bake`, `package`, `share`, `status`, `demo`.

## Providers

| Provider | Purpose | Configuration |
|---|---|---|
| `opencode` | Nano Banana 3 image generation through OpenCode | `OPENCODE_API_KEY` |
| `gemini` | Nano Banana 3 through direct Gemini API | `GEMINI_API_KEY` |
| `web` / `web_manual` | Operator-assisted Gemini web queue | No key, no paid API calls |
| `fal` (PBR) | Hosted PATINA image-to-PBR maps (paid per view) | `FAL_KEY` |
| `image` (PBR) | Same image provider as the views creates a 2×2 PBR map sheet | uses active image provider key |
| `derived` (PBR) | Deterministic local PBR fallback | No credentials; always available |
| `demo` | Offline bundled Spaceship replay / synthetic test provider | No credentials; paid calls = 0 |

Provider, model, prompt/reference hashes, seed, timestamp, errors, budget and provenance are recorded per run/artifact. See [docs/providers.md](docs/providers.md) and [docs/manual-web-mode.md](docs/manual-web-mode.md).

## Web workbench

- **Runs:** cards with preview/status/next action, search-free run list, delete run (with confirmation; refuses while an action is running), Launch offline demo (bundled Spaceship).
- **Workbench:** node graph (14 stages) with hover tooltips and selectable stage-only inspector; top-bar **Next** with short state-aware label, live activity banner and SSE logs.
- **Inspector:** only shows the selected stage's controls when a node is selected (views, retry all, bake/package/share actions, PBR acceptance, art direction) and general run controls otherwise (continue, provider/seed/max paid calls, views, provenance).
- **Preview tabs:** Gallery (all images + filters + fullscreen viewer), 3D model (GLB viewer + live map remap), Iterations (latest vs any bake version in 3D), Views, UV atlas, Coverage, Logs.
- **Settings:** provider flags, Blender path, write-only API keys, movable workspace folder, restart, bake defaults, workspace health.

## Geometry import

| Format | Loader | Notes |
|---|---|---|
| `.obj` | built-in parser | UVs, normals, materials |
| `.fbx` | Assimp (`assimp-py`) | binary/ASCII FBX, UVs, materials; works without Blender |
| `.glb` / `.gltf` | Assimp | embedded/external buffers, UVs, materials |
| `.stl` | Assimp + xatlas | no UVs in STL → automatic UV atlas generated |
| `.ply` | Assimp | UVs when present, else xatlas auto-UV |
| `.usd` / `.usda` / `.usdc` / `.usdz` | OpenUSD (`usd-core`) | prim transforms, units, triangulation, UVs, normals, material binding names |
| anything else | optional Blender fallback | only if `FASTTEXTURE_BLENDER` / Settings path is configured |

## Current limitations

- Direct geometry import supports OBJ, FBX, GLB/GLTF, STL, PLY and USD/USDA/USDC/USDZ natively; STL without UVs is auto-unwrapped with xatlas. Blender is optional (only needed as a fallback for formats outside that list); USD point-instancer/instancing setups are not expanded.
- Built-in upscaling to 4K/8K is not implemented yet; bake atlas default is 1024² (source views are 1024²). A lightweight Real-ESRGAN + deterministic data-map upscaler is planned.
- Neural/AI PBR is an estimate; cloud PBR (image/fal) requires review in PBR Acceptance, and derived fallbacks are used for missing channels.
- Generated-view consistency is guided and checked, not mathematically guaranteed; use Retry/Reject where needed.
- Manual web mode deliberately does not automate login, CAPTCHA or browser scraping.
- The node graph is a controlled pipeline editor, not a general visual-programming environment.

## Architecture & security

```text
FastAPI / CLI
   -> Run controller (typed state, budgets, idempotency, PBR review)
   -> Geometry engine -> view packets -> image providers -> registration
   -> PBR providers (derived / image / fal) -> PBR acceptance -> surface baker
   -> Coverage -> Package (GLB, textures, manifest) -> Share (static report)
```

Read [docs/architecture.md](docs/architecture.md), [docs/run-format.md](docs/run-format.md), [docs/api.md](docs/api.md) and [docs/threat-model.md](docs/threat-model.md).

FastTexture binds to `127.0.0.1` by default. API keys stay server-side in the control home; file access is workspace-jailed; uploads are limited; paid calls are idempotent and budget-limited; share exports are sanitized. See [SECURITY.md](SECURITY.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
