"""State machine allowlist and next-action text."""
from __future__ import annotations

import pytest

from fasttexture.core.errors import StateError
from fasttexture.core.runstore import derive_next_action
from fasttexture.core.schemas import AssetInfo, RunDoc, RunState
from fasttexture.core.state_machine import (
    ACTIONS_BY_STATE,
    NODE_IDS,
    NODE_ORDER,
    check_action,
)


def _doc(state: RunState) -> RunDoc:
    return RunDoc(run_id="r", name="r",
                  asset=AssetInfo(name="r", mesh_path="inputs/m.obj"),
                  state=state)


def test_only_allowed_actions_per_state():
    # intake allows next/retry only
    check_action(RunState.INTAKE, "next")
    check_action(RunState.INTAKE, "retry")
    with pytest.raises(StateError):
        check_action(RunState.INTAKE, "bake")
    with pytest.raises(StateError):
        check_action(RunState.INTAKE, "approve_style")

    # review state requires an explicit approval (not silent advancement)
    with pytest.raises(StateError):
        check_action(RunState.NEEDS_STYLE_REVIEW, "next")
    check_action(RunState.NEEDS_STYLE_REVIEW, "approve_style")

    # terminal states still allow free iteration
    check_action(RunState.DONE, "bake")
    check_action(RunState.DONE, "share")

    # lock is legal everywhere
    for state in RunState:
        check_action(state, "lock")


def test_every_state_has_actions_defined():
    for state in RunState:
        assert state in ACTIONS_BY_STATE, f"no actions defined for {state}"


def test_node_topology_is_fixed_and_complete():
    ids = [n[0] for n in NODE_ORDER]
    assert ids == NODE_IDS
    assert len(ids) == 14
    assert ids[0] == "intake" and ids[-1] == "share"
    assert "surface_bake" in ids and "coverage_repair" in ids


def test_every_state_has_next_action_text():
    for state in RunState:
        text = derive_next_action(_doc(state))
        assert text.strip(), f"no next-action text for {state}"
