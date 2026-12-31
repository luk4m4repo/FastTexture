# HTTP API

The API is same-origin and intended for `127.0.0.1`. All paths are relative to the local server. Set `FASTTEXTURE_API_TOKEN` to require a bearer token for state-changing calls.

## Health and providers

- `GET /api/health` — service/version/workspace-safe health information.
- `GET /api/providers/status` — configured availability booleans only. Secret values are never returned.

## Uploads and runs

- `POST /api/uploads` — multipart mesh/reference upload. Returns sanitized file descriptors.
- `GET /api/runs` — run summaries.
- `POST /api/runs` — create a run from uploaded/workspace paths:

```json
{
  "name": "asset-name",
  "mesh_path": "uploads/<id>/mesh.obj",
  "reference_paths": ["uploads/<id>/reference.png"],
  "provider": "opencode",
  "art_direction": "weathered painted metal, keep decals exact",
  "auto_approve": false
}
```

A complete offline demo can be created with:

```json
{"demo": true, "name": "Demo", "provider": "demo", "auto_approve": true}
```

- `GET /api/runs/{run_id}` — full run state, nodes, views, maps, coverage and logs.
- `PUT /api/runs/{run_id}/art_direction` — body `{"text": "..."}`.
- `POST /api/runs/{run_id}/settings` — provider, seed and/or bake settings.

## Actions

`POST /api/runs/{run_id}/action`

```json
{"action": "retry", "view": "back_left", "note": "less rust, keep 07"}
```

Registered actions: `next`, `approve_style`, `retry`, `bake`, `package`, `share`, `lock`, `accept_view`, `reject_view`, `web_jobs`, `import_web`.

The controller rejects unknown actions and invalid state transitions. Retrying invalidates only the affected downstream branch; `bake` does not call a cloud provider.

## Progress and manual work

- `GET /api/runs/{run_id}/events` — Server-Sent Events for status/progress.
- `GET /api/runs/{run_id}/web_jobs` — manual Gemini-web jobs and import status.
- `POST /api/runs/{run_id}/action` with `web_jobs` or `import_web` — prepare jobs or import downloaded results.

## Artifacts and sharing

- `GET /api/artifacts/{run_id}/{path}` — workspace-jailed artifact response. Traversal and absolute paths are rejected.
- `POST /api/runs/{run_id}/action` with `share` — create a sanitized static share bundle.

Static share mode uses relative `share_data.json` and does not require this API.
