# Public release checklist

FastTexture is published only after every applicable item is checked.

## Product

- [ ] Offline demo completes from intake through package/share with no network.
- [ ] `fasttexture ui` serves the workbench and the demo is visible.
- [ ] New Run, Next, style approval, retry, bake, package and share work through both CLI and UI.
- [ ] Generated-view registration and PBR fallback tests pass.
- [ ] Static share report loads on a static server without `/api`.

## Security

- [ ] No `.env`, keys, private meshes, reference art or production runs in git status/history.
- [ ] No secrets in API responses, browser data, logs, manifests or share exports.
- [ ] Artifact traversal, upload limits and arbitrary URL/code execution tests pass.
- [ ] `pip-audit`, `npm audit`, Ruff, pytest and frontend build pass.
- [ ] CodeQL and secret scanning are enabled.
- [ ] `SECURITY.md` and `docs/threat-model.md` match actual behavior.

## Content and licensing

- [ ] Repository name confirmed: **FastTexture**.
- [ ] Apache-2.0 LICENSE present and compatible with all included code.
- [ ] No StableGen/GPL implementation code copied.
- [ ] Example assets are rights-cleared and their source/license is documented.
- [ ] Provider costs, data-sharing behavior and limitations are documented.
- [ ] Screenshots/GIFs contain no private assets or credentials.

## GitHub

- [ ] Clean initial history and default branch `main`.
- [ ] README quickstart works from a fresh clone.
- [ ] CI, CodeQL, secret scanning and dependency alerts enabled.
- [ ] Issues and private vulnerability reporting enabled.
- [ ] Final review of repository description, homepage and release notes.
- [ ] Publish only after explicit operator approval of public visibility and included assets.
