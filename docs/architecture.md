# Architecture

FastTexture separates cloud inference from deterministic asset processing. The UI never owns pipeline business logic, and provider adapters never decide whether a view is acceptable.

## Layers

### Run controller

The controller owns `run.json`, task dependencies, locks, budgets, content hashes and resume behavior. A request is identified by the prompt, ordered references, model and generation settings. A completed request hash is never executed again during that run.

The controller also marks downstream artifacts stale when an input changes. Editing blend parameters invalidates only the bake; replacing one generated view invalidates that view's PBR and the bake.

### Geometry engine

Reads UV-mapped geometry and produces orthographic clay views, cameras, depth/material-ID guides, triangle/UV packets and visibility information. The small CPU rasterizer is deliberately inspectable and deterministic; heavier conversions may use a configured headless Blender, but never a local AI model.

### Image providers

`gemini`, `opencode`, `web` and `demo` implement the same generation interface. The style draft uses two informative views. Sequential generation includes the design contract, current guide and the best overlapping accepted prior views—not an unbounded chat history.

### Registration and acceptance

Generated output is normalized and fitted to the clay camera using crop/pad and limited scale/translation. Pose or silhouette changes beyond tolerance are rejected or sent for review. PBR is only called for accepted views.

### PBR providers

`fal_patina` supplies hosted PBR inference; `derived` provides deterministic fallback maps. Channels are selected independently. BaseColor defaults to `preserve_art`, so decals and authored markings are not blindly replaced by a predicted albedo.

### Surface baker

For each UV texel and view, the baker combines visibility, frontality, footprint, frame/depth-edge confidence, registration confidence and consistency. Outlier views are rejected. Data maps use robust weighted blending; BaseColor separates low-frequency illumination from high-frequency authored detail. Normal maps are renormalized. Unseen pixels are marked and filled separately from observed pixels.

The source packets and `bake_recipe.json` are sufficient to reproduce the bake without any provider call.

### Coverage and packaging

Coverage distinguishes observed, uncovered exterior, sealed/unknown and extrapolated regions. Targeted repair cameras require budget approval. Packaging writes final maps, manifest provenance, preview geometry and a sanitized static share bundle.

## API and UI

FastAPI exposes typed run/action endpoints and workspace-jailed artifacts. The React/Three.js UI renders the same run state used by the CLI. React Flow displays the controlled node graph; it is not an arbitrary code execution environment.

## Static share mode

The frontend also has a share mode driven by relative `share_data.json`. It renders the GLB, atlas, maps, coverage and manifest without an API server. Share exports never contain credentials, private absolute paths or remote executable content.
