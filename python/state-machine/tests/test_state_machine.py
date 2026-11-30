"""Tests for the machine itself: firing, guards, hooks, history, and diagrams."""

import pytest

from state_machine import (
    Transition,
    TransitionError,
    TransitionRecord,
    WILDCARD,
    StateMachine,
)


def order_machine(**kwargs):
    """draft -> review -> published, with a reject path and a wildcard cancel."""
    return StateMachine(
        initial="draft",
        transitions=[
            ("draft", "submit", "review"),
            ("review", "approve", "published"),
            ("review", "reject", "draft"),
            Transition("*", "cancel", "cancelled"),
        ],
        **kwargs,
    )


# --------------------------------------------------------------------------
# Basics
# --------------------------------------------------------------------------


def test_starts_in_the_initial_state():
    sm = order_machine()
    assert sm.current == "draft"
    assert sm.initial == "draft"
    assert sm.history == ()


def test_fire_returns_the_new_state():
    sm = order_machine()
    assert sm.fire("submit") == "review"
    assert sm.current == "review"


def test_states_are_inferred_when_not_given():
    sm = order_machine()
    assert sm.states == ("draft", "review", "published", "cancelled")


def test_states_can_be_declared_explicitly():
    sm = StateMachine(
        initial="a", states=["a", "b"], transitions=[("a", "go", "b")]
    )
    assert sm.states == ("a", "b")


def test_events_lists_each_event_once():
    sm = order_machine()
    assert sm.events == ("submit", "approve", "reject", "cancel")


def test_repr_names_the_machine_and_its_position():
    sm = StateMachine(initial="a", transitions=[("a", "go", "b")], name="deploy")
    assert "deploy" in repr(sm)
    assert "'a'" in repr(sm)
    assert "states=2" in repr(sm)


def test_transitions_property_returns_transition_objects():
    sm = order_machine()
    assert all(isinstance(tr, Transition) for tr in sm.transitions)
    assert len(sm.transitions) == 4


def test_transition_accepts_a_mapping():
    sm = StateMachine(
        initial="a",
        transitions=[{"source": "a", "event": "go", "target": "b"}],
    )
    assert sm.fire("go") == "b"


def test_transition_accepts_a_four_tuple_with_a_guard():
    sm = StateMachine(
        initial="a",
        transitions=[("a", "go", "b", lambda record: record.get("ok"))],
    )
    assert sm.can("go", {"ok": True})
    assert not sm.can("go", {"ok": False})


def test_transition_accepts_transition_objects():
    tr = Transition("a", "go", "b")
    sm = StateMachine(initial="a", transitions=[tr])
    assert sm.fire("go") == "b"
    assert sm.transitions == (tr,)


def test_self_transition_is_allowed_and_recorded():
    sm = StateMachine(initial="a", transitions=[("a", "ping", "a")])
    assert sm.fire("ping") == "a"
    assert sm.current == "a"
    assert sm.history[0].is_self_transition


def test_wildcard_constant_is_exported():
    assert WILDCARD == "*"


# --------------------------------------------------------------------------
# Errors when firing
# --------------------------------------------------------------------------


def test_unknown_event_raises_transition_error():
    sm = order_machine()
    with pytest.raises(TransitionError) as exc:
        sm.fire("teleport")
    assert "teleport" in str(exc.value)


def test_error_lists_what_is_allowed():
    sm = order_machine()
    with pytest.raises(TransitionError) as exc:
        sm.fire("approve")
    assert "submit" in str(exc.value)
    assert "cancel" in str(exc.value)


def test_unknown_event_leaves_state_and_history_untouched():
    sm = order_machine()
    with pytest.raises(TransitionError):
        sm.fire("approve")
    assert sm.current == "draft"
    assert sm.history == ()


def test_transition_error_is_a_value_error():
    sm = order_machine()
    with pytest.raises(ValueError):
        sm.fire("nope")


def test_non_string_event_is_refused():
    sm = order_machine()
    with pytest.raises(TransitionError):
        sm.fire(None)


def test_payload_must_be_a_mapping():
    sm = order_machine()
    with pytest.raises(ValueError):
        sm.fire("submit", payload=["not", "a", "mapping"])


def test_payload_is_optional():
    sm = order_machine()
    assert sm.fire("submit") == "review"


# --------------------------------------------------------------------------
# Guards
# --------------------------------------------------------------------------


def test_guard_allows_when_truthy():
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", guard=lambda r: r.get("ok"))],
    )
    assert sm.fire("go", {"ok": 1}) == "b"


def test_guard_blocks_when_falsy():
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", guard=lambda r: r.get("ok"))],
    )
    with pytest.raises(TransitionError) as exc:
        sm.fire("go", {"ok": 0})
    assert "blocked" in str(exc.value)
    assert sm.current == "a"


def test_blocked_guard_records_nothing():
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", guard=lambda r: False)],
    )
    with pytest.raises(TransitionError):
        sm.fire("go")
    assert sm.history == ()


def test_guard_sees_source_event_target_and_payload():
    seen = {}

    def guard(record):
        seen.update(
            source=record.source, event=record.event, target=record.target,
            payload=dict(record.payload), index=record.index,
        )
        return True

    sm = StateMachine(initial="a", transitions=[Transition("a", "go", "b", guard=guard)])
    sm.fire("go", {"n": 7})
    assert seen == {
        "source": "a", "event": "go", "target": "b", "payload": {"n": 7}, "index": 0,
    }


def test_guard_sees_the_real_source_for_a_wildcard_edge():
    sm = StateMachine(
        initial="a",
        transitions=[("a", "go", "b"), Transition("*", "kill", "dead", guard=lambda r: r.source == "b")],
    )
    assert not sm.can("kill")
    sm.fire("go")
    assert sm.can("kill")


def test_guard_error_message_names_the_guard():
    def within_budget(record):
        return False

    sm = StateMachine(initial="a", transitions=[Transition("a", "spend", "b", guard=within_budget)])
    with pytest.raises(TransitionError) as exc:
        sm.fire("spend")
    assert "within_budget" in str(exc.value)


def test_lambda_guard_is_named_guard_in_messages():
    sm = StateMachine(initial="a", transitions=[Transition("a", "go", "b", guard=lambda r: False)])
    with pytest.raises(TransitionError) as exc:
        sm.fire("go")
    assert "guard" in str(exc.value)


def test_guard_exception_propagates():
    def broken(record):
        raise RuntimeError("predicate bug")

    sm = StateMachine(initial="a", transitions=[Transition("a", "go", "b", guard=broken)])
    with pytest.raises(RuntimeError):
        sm.fire("go")
    assert sm.current == "a"


def test_can_does_not_run_side_effects():
    calls = []

    def guard(record):
        calls.append(record.event)
        return True

    sm = StateMachine(initial="a", transitions=[Transition("a", "go", "b", guard=guard)])
    assert sm.can("go")
    assert sm.current == "a"
    assert sm.history == ()
    assert calls == ["go"]


def test_can_accepts_payload_and_defaults_to_none():
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", guard=lambda r: r.get("v", 0) > 5)],
    )
    assert not sm.can("go")
    assert not sm.can("go", {"v": 5})
    assert sm.can("go", {"v": 6})


def test_allowed_events_respects_guards():
    sm = StateMachine(
        initial="a",
        transitions=[
            Transition("a", "go", "b", guard=lambda r: r.get("open")),
            ("a", "stay", "a"),
        ],
    )
    assert sm.allowed_events() == ("stay",)
    assert sm.allowed_events({"open": True}) == ("go", "stay")


def test_allowed_events_includes_wildcards():
    sm = order_machine()
    assert sm.allowed_events() == ("submit", "cancel")


# --------------------------------------------------------------------------
# Hooks and actions
# --------------------------------------------------------------------------


def test_action_runs_once_with_the_fired_record():
    seen = []
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", action=seen.append)],
    )
    sm.fire("go", {"x": 1})
    assert len(seen) == 1
    record = seen[0]
    assert (record.source, record.event, record.target) == ("a", "go", "b")
    assert record.index == 1
    assert record.payload == {"x": 1}


def test_hook_order_is_exit_state_change_action_enter():
    order = []
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", action=lambda r: order.append("action"))],
        on_exit={"a": lambda r: order.append("exit")},
        on_enter={"b": lambda r: order.append("enter")},
    )
    sm.fire("go")
    assert order == ["exit", "action", "enter"]


def test_entry_hook_sees_the_new_state_already_in_place():
    seen = {}
    sm = StateMachine(
        initial="a",
        transitions=[("a", "go", "b")],
        on_enter={"b": lambda r: seen.update(current=sm.current)},
    )
    sm.fire("go")
    assert seen["current"] == "b"


def test_hooks_are_not_called_when_the_guard_blocks():
    calls = []
    sm = StateMachine(
        initial="a",
        transitions=[Transition("a", "go", "b", guard=lambda r: False)],
        on_exit={"a": lambda r: calls.append("exit")},
        on_enter={"b": lambda r: calls.append("enter")},
    )
    with pytest.raises(TransitionError):
        sm.fire("go")
    assert calls == []


def test_action_error_leaves_the_state_changed_and_history_recorded():
    def explode(record):
        raise RuntimeError("downstream failed")

    sm = StateMachine(initial="a", transitions=[Transition("a", "go", "b", action=explode)])
    with pytest.raises(RuntimeError):
        sm.fire("go")
    assert sm.current == "b"
    assert len(sm.history) == 1


def test_exit_hook_error_prevents_the_transition():
    def explode(record):
        raise RuntimeError("no")

    sm = StateMachine(initial="a", transitions=[("a", "go", "b")], on_exit={"a": explode})
    with pytest.raises(RuntimeError):
        sm.fire("go")
    assert sm.current == "a"
    assert sm.history == ()


# --------------------------------------------------------------------------
# History and reset
# --------------------------------------------------------------------------


def test_history_records_each_fired_transition_in_order():
    sm = order_machine()
    sm.fire("submit")
    sm.fire("reject")
    sm.fire("submit")
    assert [(r.source, r.event, r.target) for r in sm.history] == [
        ("draft", "submit", "review"),
        ("review", "reject", "draft"),
        ("draft", "submit", "review"),
    ]
    assert [r.index for r in sm.history] == [1, 2, 3]


def test_history_is_immutable_from_the_outside():
    sm = order_machine()
    sm.fire("submit")
    history = sm.history
    assert isinstance(history, tuple)
    with pytest.raises(AttributeError):
        history.append("nope")


def test_records_are_frozen():
    record = TransitionRecord(source="a", event="go", target="b", payload={})
    with pytest.raises(Exception):
        record.source = "z"


def test_record_get_tolerates_a_missing_key():
    record = TransitionRecord(source="a", event="go", target="b", payload={"k": 1})
    assert record.get("k") == 1
    assert record.get("missing") is None
    assert record.get("missing", "fallback") == "fallback"


def test_reset_returns_to_the_initial_state_and_clears_history():
    sm = order_machine()
    sm.fire("submit")
    assert sm.reset() == "draft"
    assert sm.current == "draft"
    assert sm.history == ()


def test_reset_can_jump_to_another_state():
    sm = order_machine()
    assert sm.reset("published") == "published"
    assert sm.current == "published"


def test_reset_to_an_unknown_state_raises():
    sm = order_machine()
    with pytest.raises(ValueError):
        sm.reset("nowhere")


def test_reset_does_not_replay_hooks():
    calls = []
    sm = StateMachine(initial="a", transitions=[("a", "go", "b")], on_enter={"a": lambda r: calls.append("a")})
    sm.reset()
    assert calls == []


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------


def test_terminal_states_have_no_outgoing_edge():
    sm = StateMachine(
        initial="queued",
        transitions=[("queued", "start", "building"), ("building", "pass", "done"),
                     ("building", "fail", "failed")],
    )
    assert sm.terminal_states() == ("done", "failed")


def test_a_wildcard_edge_makes_every_state_non_terminal():
    assert order_machine().terminal_states() == ()


def test_reachable_states_follows_edges_from_initial():
    sm = StateMachine(
        initial="a",
        transitions=[("a", "go", "b"), ("b", "go", "c"), ("x", "go", "y")],
    )
    assert sm.reachable_states() == ("a", "b", "c")


def test_unreachable_states_are_reported():
    sm = StateMachine(
        initial="a",
        states=["a", "b", "orphan"],
        transitions=[("a", "go", "b")],
    )
    assert sm.unreachable_states() == ("orphan",)


def test_a_clean_machine_reports_no_unreachable_states():
    assert order_machine().unreachable_states() == ()


# --------------------------------------------------------------------------
# Mermaid
# --------------------------------------------------------------------------


def test_mermaid_has_the_header_initial_edge_and_terminals():
    sm = StateMachine(
        initial="queued",
        transitions=[("queued", "start", "building"), ("building", "pass", "done")],
    )
    lines = sm.to_mermaid().splitlines()
    assert lines[0] == "stateDiagram-v2"
    assert "    [*] --> queued" in lines
    assert "    queued --> building: start" in lines
    assert "    done --> [*]" in lines


def test_mermaid_labels_guards_by_name():
    def within_budget(record):
        return True

    sm = StateMachine(
        initial="a", transitions=[Transition("a", "spend", "b", guard=within_budget)]
    )
    assert "a --> b: spend [within_budget]" in sm.to_mermaid()


def test_mermaid_includes_the_transition_label():
    sm = StateMachine(
        initial="a", transitions=[Transition("a", "go", "b", label="record audit")]
    )
    assert "a --> b: go / record audit" in sm.to_mermaid()


def test_mermaid_expands_a_wildcard_to_the_states_without_a_specific_handler():
    sm = StateMachine(
        initial="a",
        transitions=[
            ("a", "go", "b"),
            Transition("b", "cancel", "cancelled"),
            Transition("*", "cancel", "cancelled"),
        ],
    )
    diagram = sm.to_mermaid()
    # "a" has no specific cancel handler, so the wildcard covers it.
    assert "    a --> cancelled: cancel" in diagram
    # "b" does, so the wildcard must not draw it a second time.
    assert diagram.count("b --> cancelled: cancel") == 1


def test_mermaid_expands_a_wildcard_into_its_own_target_too():
    # A wildcard edge is literal: from "cancelled", "cancel" is a self-transition.
    # That is exactly what fire() does, so the diagram must show it.
    sm = order_machine()
    diagram = sm.to_mermaid()
    assert "cancelled --> cancelled: cancel" in diagram
    assert "draft --> cancelled: cancel" in diagram
