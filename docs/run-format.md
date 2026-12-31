# Run and artifact format

FastTexture runs are folders, not opaque database records. `RUN.md` is the human entry point; `run.json` is the machine state used by CLI and UI.

## Run root

```text
RUN.md
art_direction.md
run.json
refs/
view_packets/
generated_views/
pbr_packets/
bake/
previews/
web_jobs/
package/
share/
```

## `run.json`

Versioned run state: ID, asset, provider, status, budgets, art direction, references, node states, views, bake versions, coverage, logs and artifact paths. Node states are `pending`, `running`, `needs_review`, `failed`, `stale`, `locked` or `done`.

## View packet

Camera/projection, clay/depth/normal/material-ID guides, visibility data and generation settings. Packet and reference hashes are used for idempotency and dependency invalidation.

## Surface packet

Accepted source image, registration result, PBR channels and uncertainties, per-channel provenance, source/guide/PBR hashes. These packets allow unlimited re-bakes without network calls.

## Bake recipe

Atlas resolution, map settings, facing/confidence weights, outlier threshold, seam policy, dilation/fill policy and source hashes. Every bake creates a new version rather than overwriting provider originals.

## Coverage report

Per-surface and per-texel observed-view counts, uncovered exterior, sealed/unknown and extrapolated regions, plus proposed repair cameras and their approval state.

## Manifest

Final texture names, resolution, UDIM, color spaces and normal convention, plus per-map source provenance. It also references validation, previews and the sanitized share bundle.

## Share bundle

`share/` contains only relative asset paths and sanitized metadata. It is safe for static hosting after reviewing that the included artwork itself is intended for publication.
