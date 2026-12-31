#!/usr/bin/env python3
"""Generate FastTexture's sample asset (mesh + references) into a folder.

The demo run inside FastTexture does this automatically; this script exists so
you can inspect or reuse the generated sample outside the pipeline:

    python examples/generate_sample_asset.py [--out ./sample_asset]

Outputs:
    demo_mesh.obj   UV sphere (body/belt/caps materials, 840 tris)
    ref_a.png       synthetic palette reference (non-AI)
    ref_b.png       synthetic pattern reference (non-AI)

Both images are generated from code — no third-party assets, no network.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="./sample_asset", help="output folder")
    args = ap.parse_args()

    from fasttexture.demo.sample import _ref_a, _ref_b, build_sample_obj  # synthetic reference art

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    mesh = out / "demo_mesh.obj"
    mesh.write_text(build_sample_obj(), encoding="utf-8")
    ref_a, ref_b = out / "ref_a.png", out / "ref_b.png"
    _ref_a(ref_a)
    _ref_b(ref_b)

    print(f"wrote {mesh}")
    print(f"wrote {ref_a}")
    print(f"wrote {ref_b}")
    print()
    print("use them:")
    print(f"  fasttexture new my_asset --mesh {mesh} --ref {ref_a} --ref {ref_b} "
          "--provider demo")
    print("  fasttexture next   # repeat until done (or: fasttexture demo)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
