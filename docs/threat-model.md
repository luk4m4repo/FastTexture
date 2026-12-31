# Threat model

## Deployment assumption

FastTexture is a single-operator local application bound to `127.0.0.1`. It is not designed or audited as a public multi-tenant service. Public sharing is performed by exporting a static bundle, not by exposing the API.

## Assets to protect

- Gemini, OpenCode and fal credentials and account balances.
- Proprietary meshes, references, generated views and production run folders.
- Local filesystem contents outside the configured workspace.
- Integrity of the final textures and the operator's art direction.
- Availability of the local machine and cloud-provider quotas.

## Trust boundaries

1. Browser ↔ local FastAPI process.
2. Workspace files ↔ parser/rasterizer/baker.
3. FastTexture ↔ external image/PBR providers.
4. Private run folder ↔ static share bundle.
5. Source repository ↔ third-party dependencies and CI.

## Main threats and mitigations

| Threat | Mitigation |
|---|---|
| Secret leakage to browser/log/git/share | Server-only env config, redacted errors, no secrets in schemas, sanitized exports, secret scanning |
| Path traversal or arbitrary local file read | Canonical workspace jail, relative artifact IDs, upload allowlists |
| Arbitrary code/shell execution | Registered typed actions only; fixed converter arguments; no arbitrary node code |
| SSRF through user URLs | No arbitrary URL fetch; references are uploads or workspace files |
| Paid-call replay/retry abuse | Content-hash idempotency, budgets, per-action validation and optional API token |
| Malformed generated/PBR data | File/type/dimension checks, registration, per-channel fallback |
| Stored XSS in prompts/logs | React text rendering and escaped static reports; no raw user HTML |
| Public exposure by accident | Loopback default, same-origin API, explicit warned host override, static-only sharing |
| Dependency compromise | Lockfiles, CI dependency audits, CodeQL and reviewed upgrades |
| Proprietary assets published accidentally | Clean repo, example-asset review, sanitized export and explicit publication gate |

## Residual risk

Generated and PBR output can be artistically or physically wrong. Validation reduces but does not eliminate this risk. Cloud providers receive the views/reference images needed for the selected operation; their retention and privacy terms apply. Browser-web mode remains a manual operator workflow and must not be converted into unattended credential automation without a new security review.

## Public hosting

If a hosted multi-user version is ever added, it requires a separate design covering authentication, per-user workspaces, authorization, CSRF, job quotas, provider-key ownership, rate limiting, audit logging, secure deployment and data deletion. The current local threat model does not cover that scenario.
