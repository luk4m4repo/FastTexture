# Art direction and iteration

FastTexture works best when `art_direction.md` is short, specific and visual. It is not necessary to write a long prompt for every view; the run controller adds camera/style guidance.

## A useful starting template

```md
Asset: weathered sci-fi utility ship
Finish: worn charcoal painted metal with restrained bare-metal edges
Palette: graphite, faded ochre panels, muted orange markings
Decals: keep “07” exactly; white stencil, no invented text
Wear: fine scratches and edge chips, not large rust blobs
Avoid: plastic gloss, dramatic studio shadows, changed proportions,
new panels, extra antennas, changed cockpit shape
PBR: painted areas dielectric; exposed fasteners metallic
```

Include one or more reference images. State what must remain exact and what may vary.

## Recommended iteration loop

1. Run free geometry preparation.
2. Generate the style draft and two informative views.
3. Edit art direction before approving the full view set.
4. Lock views that are correct.
5. Retry only weak views with a short note, for example:
   - `less rust, keep 07 exactly`
   - `same layout, darker cockpit glass`
   - `match the front_right palette`
6. Re-run PBR only for changed views.
7. Re-bake for free to adjust confidence, seams and fill behavior.
8. Inspect the atlas, coverage and textured 3D preview before packaging.

## What changes what

| Change | Invalidated work | New paid calls? |
|---|---|---|
| Blend/confidence/seam settings | Bake only | No |
| PBR provider or channel fallback | PBR and bake for affected views | Only if cloud PBR is selected |
| Per-view prompt note | That view, its PBR and bake | Only that view |
| Global art direction | Dependent generated views and downstream | Potentially; the controller shows the stale branch first |
| Geometry or UVs | Geometry packets and all downstream work | Yes, effectively a new asset version |
| Blend-only review or preview | Nothing upstream | No |

Lock approved views before experimenting elsewhere. Raw provider output is immutable, so every retry remains inspectable and reversible.
