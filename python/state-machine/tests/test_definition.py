"""Tests for the definition contract: a bad machine is rejected when it is built."""

import pytest

from state_machine import (
    DefinitionError,
    StateMachine,
    StateMachineError,
    Transition,
    TransitionRecord,
)


# --------------------------------------------------------------------------
# Error hierarchy
# --------------------------------------------------------------------------


def test_definition_error_is_a_value_error():
    assert issubclass(DefinitionError, ValueError)
    assert issubclass(DefinitionError, StateMachineError)


def test_state_machine_error_is_a_value_error():
    assert issubclass(StateMachineError, ValueError)


# --------------------------------------------------------------------------
# Initial state
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "   ", None, 3])
def test_initial_must_be_a_non_empty_string(bad):
    with pytest.raises(DefinitionError):
        StateMachine(initial=bad)


def test_initial_must_be_a_declared_state():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="ghost", states=["a"], transitions=[])
    assert "ghost" in str(exc.value)


def test_a_machine_with_no_transitions_is_valid():
    sm = StateMachine(initial="only")
    assert sm.current == "only"
    assert sm.states == ("only",)
    assert sm.terminal_states() == ("only",)
    assert sm.allowed_events() == ()


# --------------------------------------------------------------------------
# States
# --------------------------------------------------------------------------


def test_states_must_not_be_empty_when_given():
    with pytest.raises(DefinitionError):
        StateMachine(initial="a", states=[])


@pytest.mark.parametrize("bad", ["", "  ", None, 1])
def test_each_state_must_be_a_non_empty_string(bad):
    with pytest.raises(DefinitionError):
        StateMachine(initial="a", states=["a", bad])


def test_duplicate_states_are_rejected():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="a", states=["a", "b", "a"])
    assert "duplicate" in str(exc.value)


def test_wildcard_cannot_be_a_state():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="a", states=["a", "*"])
    assert "reserved" in str(exc.value)


# --------------------------------------------------------------------------
# Transitions
# --------------------------------------------------------------------------


def test_unknown_source_is_rejected():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="a", states=["a", "b"], transitions=[("zzz", "go", "b")])
    assert "zzz" in str(exc.value)


def test_unknown_target_is_rejected():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="a", states=["a"], transitions=[("a", "go", "zzz")])
    assert "zzz" in str(exc.value)


def test_duplicate_source_event_pair_is_rejected():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(
            initial="a",
            transitions=[("a", "go", "b"), ("a", "go", "c")],
        )
    assert "deterministic" in str(exc.value)


def test_the_same_event_from_different_states_is_fine():
    sm = StateMachine(
        initial="a",
        transitions=[("a", "go", "b"), ("b", "go", "a")],
    )
    assert sm.fire("go") == "b"
    assert sm.fire("go") == "a"


def test_wildcard_plus_specific_transition_for_the_same_event_is_fine():
    sm = StateMachine(
        initial="a",
        transitions=[("a", "go", "b"), ("*", "go", "z"), ("b", "go", "z")],
    )
    assert sm.fire("go") == "b"
    assert sm.fire("go") == "z"


def test_specific_transition_beats_the_wildcard():
    sm = StateMachine(
        initial="a",
        transitions=[("*", "go", "generic"), ("a", "go", "specific")],
    )
    assert sm.fire("go") == "specific"


def test_two_wildcards_for_the_same_event_are_rejected():
    with pytest.raises(DefinitionError):
        StateMachine(
            initial="a",
            transitions=[("*", "go", "x"), ("*", "go", "y")],
        )


@pytest.mark.parametrize("bad", [(), ("a",), ("a", "go"), ("a", "go", "b", None, "extra")])
def test_a_transition_sequence_of_the_wrong_length_is_rejected(bad):
    with pytest.raises(DefinitionError):
        StateMachine(initial="a", transitions=[bad])


def test_a_non_transition_object_is_rejected():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="a", transitions=[42])
    assert "int" in str(exc.value)


def test_a_mapping_without_the_required_keys_is_rejected():
    with pytest.raises(DefinitionError):
        StateMachine(initial="a", transitions=[{"source": "a", "target": "b"}])


@pytest.mark.parametrize("field_name", ["source", "event", "target"])
@pytest.mark.parametrize("bad", ["", "  ", None, 5])
def test_transition_fields_must_be_non_empty_strings(field_name, bad):
    kwargs = {"source": "a", "event": "go", "target": "b"}
    kwargs[field_name] = bad
    with pytest.raises(DefinitionError) as exc:
        Transition(**kwargs)
    assert field_name in str(exc.value)


def test_a_wildcard_target_is_rejected():
    with pytest.raises(DefinitionError) as exc:
        Transition("*", "go", "*")
    assert "target" in str(exc.value)


def test_a_non_callable_guard_is_rejected():
    with pytest.raises(DefinitionError):
        Transition("a", "go", "b", guard="not callable")


def test_a_non_callable_action_is_rejected():
    with pytest.raises(DefinitionError):
        Transition("a", "go", "b", action=42)


def test_transition_describe_includes_the_edge():
    assert Transition("a", "go", "b").describe() == "a --go--> b"


def test_transition_describe_names_the_guard():
    def ready(record):
        return True

    assert "[ready]" in Transition("a", "go", "b", guard=ready).describe()


# --------------------------------------------------------------------------
# Hooks
# --------------------------------------------------------------------------


def test_a_hook_for_an_unknown_state_is_rejected():
    with pytest.raises(DefinitionError) as exc:
        StateMachine(initial="a", transitions=[], on_enter={"ghost": lambda r: None})
    assert "ghost" in str(exc.value)


def test_a_non_callable_hook_is_rejected():
    with pytest.raises(DefinitionError):
        StateMachine(initial="a", transitions=[], on_exit={"a": "nope"})


def test_name_must_be_a_non_empty_string():
    with pytest.raises(DefinitionError):
        StateMachine(initial="a", name="")


# --------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------


def test_a_record_defaults_to_index_zero():
    assert TransitionRecord(source="a", event="go", target="b", payload={}).index == 0


def test_a_record_reports_self_transitions():
    record = TransitionRecord(source="a", event="go", target="a", payload={})
    assert record.is_self_transition
