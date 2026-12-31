# Providers

FastTexture uses environment-based server configuration. Keys are never requested by or returned to the browser.

## OpenCode image generation

```text
OPENCODE_API_KEY=...
```

The adapter calls OpenCode's native Google image endpoint with `gemini-nano-banana-3`, using your OpenCode workspace balance. The Go subscription is not assumed to cover image models. Multiple reference images, seed, aspect ratio and image size are passed where supported. Usage/cost metadata is recorded when returned.

## Direct Gemini

```text
GEMINI_API_KEY=...
```

The adapter calls Gemini `generateContent` with Nano Banana 3. Billing and any subscription-related credits are managed by your Google AI Studio/Google Cloud account. FastTexture does not use or automate the consumer Gemini web session.

## Manual Gemini web (`web`)

No API key is used and no paid request is made. `web-jobs` creates one folder per pending view with a prompt, ordered references and instructions. You upload those references and paste the prompt into Gemini web yourself, then place the result in the import inbox. `import-web` runs the same registration and acceptance checks as any other provider.

## Hosted PBR (`fal_patina`)

```text
FAL_KEY=...
```

The adapter submits accepted views to hosted PATINA through the fal queue API and retrieves albedo/normal/roughness/metalness/height outputs when available. Output is treated as an estimate and registered/checked before use. PBR failure invokes the deterministic channel fallback and records a warning.

## Deterministic PBR (`derived`)

No credentials. This is the guaranteed fallback for roughness, metallic, normal, height and AO. It is deliberately identified in the manifest as `derived`, not as full neural PBR.

## Synthetic demo (`demo`)

No network or credentials. The demo provider generates deterministic images from clay/material-ID guides so the complete pipeline and UI can be tested offline. It is not an AI model and must not be presented as one.

## Provider selection

- `gemini`: direct Gemini only.
- `opencode`: OpenCode only.
- `web`: manual only; paid providers are forbidden.
- `auto`: Gemini → OpenCode → web, with every fallback logged. Moving from manual mode back to a paid provider requires explicit approval.

For unattended production runs, pin a specific provider instead of relying on silent fallback.
