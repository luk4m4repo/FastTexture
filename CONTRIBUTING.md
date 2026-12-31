# Contributing to FastTexture

Thanks for helping improve FastTexture.

## Ground rules

- Keep the tool local-first and provider-agnostic.
- Never add code that executes arbitrary Python, shell commands, node snippets, or remote URLs from an API request.
- Never commit secrets, private production assets, or generated run workspaces.
- Do not copy StableGen or other GPL-licensed implementation code. FastTexture is Apache-2.0; contributions must be compatible.
- New providers must implement the existing typed adapter interface and sanitize errors. No provider-specific HTTP logic belongs in the run controller.

## Development setup

```powershell
uv venv
uv pip install -e ".[dev]"
uv run pytest
cd ui
npm ci
npm run build
cd ..
uv run fasttexture demo
uv run fasttexture ui
```

The demo is fully offline and uses a clearly labeled synthetic provider, not an AI model.

## Changes

- Add or update tests for behavior changes, especially idempotency, fallbacks, registration, path safety and share sanitization.
- Update `PROJECT_PLAN.md` and `docs/` for contract changes. New providers, public hosting, local model inference, arbitrary node execution, or Gemini-web automation require an explicit design decision first.
- Keep API schemas backward-compatible where practical and increment artifact schema versions when required.
- Run `pytest`, `ruff check src tests`, and `npm run build` before submitting a PR.

## Security

Read `SECURITY.md` and `docs/threat-model.md`. Do not open public issues for unredacted vulnerabilities.
