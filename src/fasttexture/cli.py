"""FastTexture CLI — every core operation, same controller as the API.

    fasttexture new|next|status|bake|retry|web-jobs|import-web|package|share|demo|ui
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .core.errors import FastTextureError, StateError
from .core.runstore import RunStore, list_runs
from .core.schemas import RunState
from .core.workspace import ensure_workspace


def _workspace(args: argparse.Namespace) -> Path:
    if getattr(args, "workspace", None):
        os.environ["FASTTEXTURE_WORKSPACE"] = str(args.workspace)
    from .env import load_env

    load_env()  # also pick up WORKSPACE/.env after -w/--workspace is known
    return ensure_workspace()


def _resolve_run(args: argparse.Namespace) -> str:
    run_id = getattr(args, "run", None)
    if run_id:
        return run_id
    runs = list_runs()
    if not runs:
        raise FastTextureError("no runs in this workspace — start one with `fasttexture new` "
                               "or try `fasttexture demo`")
    return runs[0]   # list_runs is newest-first


def _print_state(ctrl: Any, doc: Any) -> None:
    print(f"run      {doc.run_id}")
    print(f"state    {doc.state.value}")
    print(f"next     {doc.next_action}")
    print(f"budget   {doc.budget.paid_calls}/{doc.budget.max_paid_calls} paid calls, "
          f"${doc.budget.cost_usd:.3f}/${doc.budget.max_cost_usd:.2f}")
    if doc.stale_nodes:
        print(f"stale    {', '.join(doc.stale_nodes)}")


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def cmd_new(args: argparse.Namespace) -> int:
    from .pipeline.controller import create_run

    ws = _workspace(args)
    art = args.art_direction or ""
    if args.art_direction_file:
        art = Path(args.art_direction_file).read_text(encoding="utf-8")
    refs = list(args.ref or [])
    if args.refs_dir:
        for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
            refs += [str(p) for p in sorted(Path(args.refs_dir).glob(ext))]
    run_id = create_run(
        ws, name=args.name, mesh_path=args.mesh, reference_paths=refs,
        provider=args.provider, art_direction=art, auto_approve=args.auto_approve,
        views=args.views, view_names=_cli_views(args), seed=args.seed,
        pbr_provider=args.pbr,
    )
    doc = RunStore(run_id, ws).load()
    print(f"created run {run_id}")
    _print_state(None, doc)
    print(f"folder    {RunStore(run_id, ws).dir}")
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController

    _workspace(args)
    run_id = _resolve_run(args)
    ctrl = RunController(run_id)
    doc = ctrl.load()
    # CLI convenience: `next` also clears the style gate after operator review
    if doc.state == RunState.NEEDS_STYLE_REVIEW and not doc.settings.auto_approve:
        res = ctrl.action("approve_style")
        print(res["message"])
        doc = ctrl.load()
        _print_state(ctrl, doc)
        return 0
    try:
        res = ctrl.action("next")
    except StateError as exc:
        print(f"state: {exc.message}", file=sys.stderr)
        _print_state(ctrl, ctrl.load())
        return 2
    print(res["message"])
    _print_state(ctrl, ctrl.load())
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    _workspace(args)
    if not args.run and not list_runs():
        print("no runs yet — try `fasttexture demo`")
        return 0
    run_id = _resolve_run(args)
    store = RunStore(run_id)
    doc = store.load()
    if args.full:
        print((store.dir / "RUN.md").read_text(encoding="utf-8"))
        return 0
    _print_state(None, doc)
    print(f"folder    {store.dir}")
    counts: dict[str, int] = {}
    for v in doc.views:
        counts[v.status.value] = counts.get(v.status.value, 0) + 1
    if counts:
        print("views     " + ", ".join(f"{k}={n}" for k, n in sorted(counts.items())))
    if doc.bakes:
        print(f"bakes     {len(doc.bakes)} (latest v{doc.latest_bake})")
    if doc.share:
        print(f"share     {doc.share.get('path')}")
    if doc.errors:
        print(f"errors    {len(doc.errors)} (see RUN.md)")
    if not args.run:
        print(f"(latest of {len(list_runs())} runs — pass a run id for another)")
    return 0


def cmd_bake(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController

    _workspace(args)
    run_id = _resolve_run(args)
    ctrl = RunController(run_id)
    if args.atlas:
        ctrl.update_settings({"bake": {"atlas_size": args.atlas}})
        print(f"atlas size set to {args.atlas} (previous bakes kept)")
    try:
        res = ctrl.action("bake")
    except FastTextureError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(res["message"])
    doc = ctrl.load()
    if doc.state == RunState.COVERAGE:
        cov = ctrl.action("next")
        print(cov["message"])
    return 0


def cmd_retry(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController

    _workspace(args)
    run_id = _resolve_run(args)
    ctrl = RunController(run_id)
    try:
        res = ctrl.action("retry", view=args.view, note=args.note)
    except FastTextureError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(res["message"])
    return 0


def cmd_web_jobs(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController
    from .pipeline.webjobs import jobs_status

    _workspace(args)
    run_id = _resolve_run(args)
    store = RunStore(run_id)
    doc = store.load()
    ctrl = RunController(run_id)
    try:
        res = ctrl.action("web_jobs")
        print(res["message"])
    except FastTextureError as exc:
        print(f"note: {exc.message}")
    jobs = jobs_status(store, doc)
    if not jobs:
        print("no web jobs yet (web_jobs are created when the next view is due)")
        return 0
    for j in jobs:
        state = "READY" if j.get("has_result") or j.get("inbox_result") else "waiting"
        print(f"  [{state:7}] {j['job_id']}  {j.get('view') or j.get('kind', '')}")
        print(f"            {j['path']}/")
    print("no paid API calls are made in web_manual mode")
    return 0


def cmd_import_web(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController

    ws = _workspace(args)
    run_id = _resolve_run(args)
    # optional: pull images from a download folder into the inbox first
    if args.inbox:
        inbox = ws / "inbox" / run_id
        inbox.mkdir(parents=True, exist_ok=True)
        n = 0
        for p in sorted(Path(args.inbox).iterdir()):
            if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                shutil.copy2(p, inbox / p.name)
                n += 1
        print(f"copied {n} image(s) into inbox/{run_id}/")
    ctrl = RunController(run_id)
    try:
        res = ctrl.action("import_web")
    except FastTextureError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(res["message"])
    doc = ctrl.load()
    _print_state(ctrl, doc)
    return 0


def cmd_package(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController

    _workspace(args)
    ctrl = RunController(_resolve_run(args))
    try:
        res = ctrl.action("package")
    except FastTextureError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(res["message"])
    return 0


def cmd_share(args: argparse.Namespace) -> int:
    from .pipeline.controller import RunController

    _workspace(args)
    ctrl = RunController(_resolve_run(args))
    try:
        res = ctrl.action("share")
    except FastTextureError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print(res["message"])
    print(f"folder: {ctrl.dir / 'share'}")
    return 0


def _cli_views(args: argparse.Namespace) -> list[str] | None:
    """Parse --view-names (comma-separated) into an explicit selection."""
    raw = getattr(args, "view_names", None)
    if not raw:
        return None
    return [part.strip().lower() for part in str(raw).split(",") if part.strip()]


def cmd_demo(args: argparse.Namespace) -> int:
    """Offline end-to-end sample: no network, no keys, auto-approved."""
    from .pipeline.controller import RunController, create_run

    ws = _workspace(args)
    run_id = create_run(
        ws, name=args.name, demo=True, sample=getattr(args, "sample", "spaceship"),
        provider="demo", auto_approve=True, views=args.views,
        view_names=_cli_views(args), seed=args.seed,
    )
    print(f"demo run created: {run_id} (offline, auto-approved, no paid calls)")
    ctrl = RunController(run_id)
    for _step in range(400):
        doc = ctrl.load()
        if doc.state in {RunState.DONE, RunState.FAILED}:
            break
        try:
            res = ctrl.action("next")
        except StateError as exc:
            print(f"blocked: {exc.message}", file=sys.stderr)
            break
        print(f"  [{doc.state.value:18}] {res['message']}")
    doc = ctrl.load()
    print()
    if doc.state == RunState.FAILED:
        print("demo FAILED — see errors:")
        for e in doc.errors[-5:]:
            print(f"  - {e.get('stage')}: {e.get('message')}")
        return 1
    print(f"state   {doc.state.value}")
    print(f"run id  {doc.run_id}")
    print(f"folder  {ctrl.dir}")
    print(f"RUN.md  {ctrl.dir / 'RUN.md'}")
    if doc.latest_bake:
        bake_dir = ctrl.dir / "bake" / f"v{doc.latest_bake}"
        print(f"bake    {bake_dir}  (BaseColor.png, coverage.png, bake_recipe.json)")
    print(f"package {ctrl.dir / 'package'}  (manifest.md, textures/, preview.glb)")
    if doc.share:
        print(f"share   {ctrl.dir / 'share'}  (index.html — open directly or `python serve.py`)")
    print(f"paid calls used: {doc.budget.paid_calls}")
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    import uvicorn

    ws = _workspace(args)
    host = args.host
    if host not in {"127.0.0.1", "localhost", "::1"}:
        print(f"WARNING: binding to {host} exposes this service beyond loopback. "
              "Set FASTTEXTURE_API_TOKEN and know what you are doing.", file=sys.stderr)
    from .api.app import create_app
    from .restart import configure_restart

    token = os.environ.get("FASTTEXTURE_API_TOKEN", "")
    print(f"FastTexture UI+API on http://{host}:{args.port}/  (workspace: {ws})")
    print(f"mutation token: {'set (X-FastTexture-Token header required)' if token else 'not set (loopback open)'}")
    config = uvicorn.Config(
        create_app(), host=host, port=args.port, log_level="info",
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    configure_restart(server, host, args.port)
    server.run()
    return 0


# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fasttexture",
        description="Local-first, cloud-assisted PBR texturing pipeline.",
    )
    p.add_argument("-w", "--workspace", help="workspace root "
                   "(default: $FASTTEXTURE_WORKSPACE or ~/.fasttexture)")
    p.add_argument("--version", action="version", version=f"fasttexture {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def add_run_arg(sp: argparse.ArgumentParser, required: bool = False) -> None:
        sp.add_argument("run", nargs="?", help="run id (default: most recent run)")

    sp = sub.add_parser("new", help="create a new run from a mesh + references")
    sp.add_argument("name", help="asset name")
    sp.add_argument("--mesh", required=True, help="mesh file (.obj; workspace-relative or any path)")
    sp.add_argument("--ref", action="append", help="reference image (repeatable)")
    sp.add_argument("--refs-dir", help="folder of reference images (png/jpg/webp)")
    from .providers.catalog import IMAGE_SPECS

    image_choices = [s.id for s in IMAGE_SPECS] + [a for s in IMAGE_SPECS for a in s.aliases]
    sp.add_argument("--provider", default="demo", choices=image_choices)
    sp.add_argument("--pbr", default="derived", choices=["derived", "fal"])
    sp.add_argument("--views", type=int, default=10, choices=[6, 10])
    sp.add_argument("--view-names", default="",
                    help="comma-separated custom selection, e.g. front,back,left,right,top "
                         "(overrides --views; min 3; catalog: front,back,left,right,top,bottom,"
                         "front_left,front_right,back_left,back_right)")
    sp.add_argument("--seed", type=int, default=0)
    sp.add_argument("--auto-approve", action="store_true",
                    help="skip operator gates (demo/testing)")
    sp.add_argument("--art-direction", default="", help="inline art direction text")
    sp.add_argument("--art-direction-file", help="path to art direction markdown")
    sp.set_defaults(func=cmd_new)

    sp = sub.add_parser("next", help="advance the run one step (also approves the style gate)")
    add_run_arg(sp)
    sp.set_defaults(func=cmd_next)

    sp = sub.add_parser("status", help="show run status / list runs")
    add_run_arg(sp)
    sp.add_argument("--full", action="store_true", help="print the whole RUN.md")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("bake", help="re-bake the UV atlas (free, repeatable)")
    add_run_arg(sp)
    sp.add_argument("--atlas", type=int, choices=[512, 1024, 2048, 4096],
                    help="atlas resolution before baking")
    sp.set_defaults(func=cmd_bake)

    sp = sub.add_parser("retry", help="invalidate a view (or failed work) and regenerate")
    add_run_arg(sp)
    sp.add_argument("--view", help="view name to retry")
    sp.add_argument("--note", help="operator note recorded on the run")
    sp.set_defaults(func=cmd_retry)

    sp = sub.add_parser("web-jobs", help="list/create manual web jobs (zero paid calls)")
    add_run_arg(sp)
    sp.set_defaults(func=cmd_web_jobs)

    sp = sub.add_parser("import-web", help="import operator-saved web job results")
    add_run_arg(sp)
    sp.add_argument("--inbox", help="copy images from this folder into the run inbox first")
    sp.set_defaults(func=cmd_import_web)

    sp = sub.add_parser("package", help="build manifest, contact sheet and preview.glb")
    add_run_arg(sp)
    sp.set_defaults(func=cmd_package)

    sp = sub.add_parser("share", help="export the sanitized static share bundle")
    add_run_arg(sp)
    sp.set_defaults(func=cmd_share)

    sp = sub.add_parser("demo", help="complete offline sample run (no network)")
    sp.add_argument("--name", default="demo_sample")
    sp.add_argument("--sample", choices=["spaceship", "synthetic"], default="spaceship",
                    help="bundled Spaceship sample (default) or tiny synthetic sphere")
    sp.add_argument("--views", type=int, default=10, choices=[6, 10])
    sp.add_argument("--view-names", default="",
                    help="comma-separated custom view selection (e.g. front,back,left,right,top)")
    sp.add_argument("--seed", type=int, default=0)
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("ui", help="start the web workbench (FastAPI + built UI)")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.set_defaults(func=cmd_ui)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FastTextureError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
