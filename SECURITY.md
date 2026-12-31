# Security Policy

## Supported versions

FastTexture is currently pre-1.0. Security fixes are applied to the latest `main` branch and the newest tagged release.

## Reporting a vulnerability

Please do not open a public issue containing credentials, proprietary assets, or an unredacted exploit. Use GitHub's private vulnerability reporting for this repository, or contact the maintainers privately. Include the affected version, impact, reproduction steps, and any suggested mitigation. We will acknowledge reports as soon as practical and coordinate disclosure.

## Security model

FastTexture is a **local-first** application. Its default trust boundary is a single operator using `127.0.0.1`. It is not a multi-tenant service and must not be exposed directly to the public internet.

Key invariants:

- API keys exist only in server environment/configuration; they are never sent back to the browser, logs, run manifests, or share exports. The loopback Settings endpoint can accept write-only key updates and stores them in the local workspace `.env`; existing values are never returned or displayed.
- State-changing HTTP endpoints (including settings and restart) accept only registered typed ops.
- State-changing HTTP endpoints accept only registered actions. There is no arbitrary Python, shell, node-code, or URL execution.
- Artifact reads and writes are confined to the configured workspace using canonical-path validation.
- Uploads are extension- and size-limited and filenames are sanitized.
- The frontend is same-origin with a restrictive Content Security Policy; prompts and logs are rendered as text, not HTML.
- Paid provider calls are idempotent and budget-limited.
- Static share bundles contain relative paths and sanitized metadata only.
- Changing the bind host is an explicit, warned-about operation, not a supported public-hosting configuration.

See [docs/threat-model.md](docs/threat-model.md) for assets, trust boundaries and mitigations.

### Dependency-audit exception

CI currently ignores exactly one upstream advisory, `CVE-2026-137940`, because the newest available Pillow release (13.0.0 at the time of the release build) has no published fix version. This is a documented temporary exception, not a blanket audit bypass; it must be re-evaluated whenever dependencies are updated.

## Handling credentials

Never commit `.env`, API keys, private meshes, reference art, Houdini projects, or production run folders. If a secret is committed, rotate it immediately, then remove it from history. Secret scanning and dependency audits run in CI, but these are backstops—not substitutes for review.
