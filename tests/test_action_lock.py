from fasttexture.action_runtime import active_action, finish_action, start_action


def test_action_lock_is_exclusive_per_run():
    assert start_action("run-a", "next")
    assert not start_action("run-a", "bake")
    assert active_action("run-a")["action"] == "next"
    assert start_action("run-b", "next")  # other runs remain independent
    finish_action("run-a")
    assert active_action("run-a") is None
    assert start_action("run-a", "bake")
    finish_action("run-a")
    finish_action("run-b")
