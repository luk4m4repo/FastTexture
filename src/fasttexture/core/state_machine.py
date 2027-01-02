"""Run state machine: states, allowed actions, node topology.

The controller only executes actions that are legal in the current state;
everything else raises :class:`StateError`.  The node list is a *fixed*
controlled topology (PROJECT_PLAN.md §10) — no arbitrary user nodes.
"""
from __future__ import annotations

from .errors import StateError
from .schemas import RunState

# Fixed node topology (order matters for staleness propagation).
NODE_ORDER: list[tuple[str, str, str]] = [
    # (id, label, type)
    ("intake", "Intake", "intake"),
    ("art_direction", "Art Direction", "art_direction"),
    ("geometry_prep", "Geometry / View Prep", "geometry"),
    ("coverage_plan", "Coverage Plan", "coverage"),
    ("style_draft", "Style Draft", "style"),
    ("sequential_views", "Sequential Views", "views"),
    ("registration", "Registration / Acceptance", "registration"),
    ("albedo_preview", "Albedo Preview", "albedo"),
    ("pbr", "PBR", "pbr"),
    ("pbr_acceptance", "PBR Acceptance", "pbr_acceptance"),
    ("geometry_maps", "Geometry Maps", "geometry"),
    ("surface_bake", "Surface Bake", "bake"),
    ("coverage_repair", "Coverage Repair", "coverage"),
    ("package", "Package", "package"),
    ("share", "Share", "share"),
]

NODE_IDS = [n[0] for n in NODE_ORDER]

# Which node is "active" while the run sits in a given state.
STATE_NODE: dict[RunState, str] = {
    RunState.INTAKE: "intake",
    RunState.PREPARE: "geometry_prep",
    RunState.STYLE_DRAFT: "style_draft",
    RunState.NEEDS_STYLE_REVIEW: "style_draft",
    RunState.VIEWS: "sequential_views",
    RunState.ALBEDO_REVIEW: "albedo_preview",
    RunState.PBR: "pbr",
    RunState.PBR_REVIEW: "pbr_acceptance",
    RunState.BAKE: "surface_bake",
    RunState.COVERAGE: "coverage_repair",
    RunState.PACKAGE: "package",
    RunState.SHARE: "share",
    RunState.DONE: "share",
    RunState.FAILED: "intake",
}

# States that wait for the operator.
REVIEW_STATES = {RunState.NEEDS_STYLE_REVIEW}

# Actions allowed per state (the API allowlist; anything else is rejected).
ACTIONS_BY_STATE: dict[RunState, set[str]] = {
    RunState.INTAKE: {"next", "retry"},
    RunState.PREPARE: {"next", "retry"},
    RunState.STYLE_DRAFT: {"next", "retry", "web_jobs", "import_web"},
    RunState.NEEDS_STYLE_REVIEW: {"approve_style", "retry", "web_jobs", "import_web"},
    RunState.VIEWS: {
        "next", "retry", "retry_all_views", "lock", "accept_view", "reject_view", "web_jobs", "import_web",
    },
    RunState.ALBEDO_REVIEW: {
        "next", "retry", "retry_all_views", "lock", "accept_view", "reject_view",
    },
    RunState.PBR: {"next", "retry", "retry_all_views", "lock", "accept_view", "reject_view", "web_jobs", "import_web"},
    RunState.PBR_REVIEW: {
        "next", "retry", "retry_all_views", "accept_pbr", "reject_pbr", "retry_pbr",
        "accept_all_pbr",
    },
    RunState.BAKE: {"next", "bake", "retry", "retry_all_views", "lock"},
    RunState.COVERAGE: {"next", "bake", "retry", "retry_all_views"},
    RunState.PACKAGE: {"next", "package", "bake", "retry", "retry_all_views"},
    RunState.SHARE: {"share", "package", "bake", "retry", "retry_all_views", "next"},
    RunState.DONE: {"share", "package", "bake", "retry", "retry_all_views"},
    RunState.FAILED: {"retry", "next"},
}

# Actions that never need a state check (always legal once a run exists).
GLOBAL_ACTIONS = {"lock"}


def check_action(state: RunState, action: str) -> None:
    if action in GLOBAL_ACTIONS:
        return
    allowed = ACTIONS_BY_STATE.get(state, set())
    if action not in allowed:
        raise StateError(f"action {action!r} is not allowed in state {state.value!r}")


def active_node(state: RunState) -> str:
    return STATE_NODE[state]


def is_terminal(state: RunState) -> bool:
    return state in {RunState.DONE, RunState.FAILED}
