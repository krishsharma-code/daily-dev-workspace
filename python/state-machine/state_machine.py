"""A small, deterministic finite state machine.

Declare the states and the transitions between them once; then ask *may this
event happen?* and *make it happen*. Standard library only.

    >>> sm = StateMachine(
    ...     initial="draft",
    ...     transitions=[("draft", "submit", "review"), ("review", "approve", "published")],
    ... )
    >>> sm.fire("submit")
    'review'
    >>> sm.can("publish")
    False

Three things make this worth a module instead of a dict of dicts:

* **Guards.** A transition can carry a predicate over the event payload, so
  ``fire("refund")`` is refused when the order is older than the refund window
  instead of the rule living in a dozen ``if`` statements at the call sites.
* **Hooks with a defined order.** Exit hook, transition action, entry hook run
  in that order, each receiving the same immutable record of what happened.
* **Diagnostics.** ``unreachable_states()``, ``terminal_states()`` and
  ``to_mermaid()`` catch the two mistakes a hand-written machine always has:
  a state nothing can enter, and a diagram that stopped matching the code.

Every rejection raises :class:`StateMachineError`, a ``ValueError`` subclass, so
one ``except`` covers a bad definition and a refused event alike.
:class:`DefinitionError` means the machine itself is wrong (raised when it is
built); :class:`TransitionError` means this event cannot happen from here
(raised when it is fired).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence, Tuple

__all__ = [
    "StateMachineError",
    "DefinitionError",
    "TransitionError",
    "Transition",
    "TransitionRecord",
    "StateMachine",
    "WILDCARD",
]

#: A transition whose ``source`` is this matches every state.
WILDCARD = "*"


class StateMachineError(ValueError):
    """Base class for every error this module raises."""


class DefinitionError(StateMachineError):
    """The machine is malformed: an unknown state, a duplicate transition, ..."""


class TransitionError(StateMachineError):
    """The event cannot be fired from the current state."""


#: ``guard(record)`` — return a truthy value to allow the transition.
Guard = Callable[["TransitionRecord"], Any]
#: ``hook(record)`` — called for an exit/entry hook or a transition action.
Action = Callable[["TransitionRecord"], None]


@dataclass(frozen=True)
class TransitionRecord:
    """What happened, or what is about to happen.

    Passed to guards, actions and hooks. ``index`` counts fired transitions
    from 1 and is ``0`` for the provisional record a guard sees, because at that
    point nothing has been recorded yet.
    """

    source: str
    event: str
    target: str
    payload: Mapping[str, Any]
    index: int = 0

    @property
    def is_self_transition(self) -> bool:
        return self.source == self.target

    def get(self, key: str, default: Any = None) -> Any:
        """Payload lookup that does not raise on a missing key."""
        return self.payload.get(key, default)


def _as_transition(item: Any) -> "Transition":
    """Accept a ``Transition``, a ``(source, event, target)`` sequence or a dict."""
    if isinstance(item, Transition):
        return item
    if isinstance(item, Mapping):
        try:
            return Transition(
                source=item["source"],
                event=item["event"],
                target=item["target"],
                guard=item.get("guard"),
                action=item.get("action"),
                label=item.get("label"),
            )
        except KeyError as exc:  # pragma: no cover - defensive
            raise DefinitionError(
                f"transition mapping is missing {exc.args[0]!r}; "
                "expected keys 'source', 'event', 'target'"
            ) from None
    if isinstance(item, (tuple, list)):
        if len(item) == 3:
            return Transition(*item)
        if len(item) == 4:
            return Transition(*item)
        raise DefinitionError(
            "a transition sequence must be (source, event, target) or "
            f"(source, event, target, guard); got {len(item)} items"
        )
    raise DefinitionError(
        f"cannot read a transition from {type(item).__name__}; "
        "use a Transition, a (source, event, target) tuple, or a mapping"
    )


@dataclass(frozen=True)
class Transition:
    """One edge: ``source`` --event--> ``target``, optionally guarded."""

    source: str
    event: str
    target: str
    guard: Optional[Guard] = None
    action: Optional[Action] = None
    label: Optional[str] = None

    def __post_init__(self) -> None:
        for field_name in ("source", "event", "target"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise DefinitionError(
                    f"transition {field_name} must be a non-empty string, "
                    f"got {value!r}"
                )
        if self.source == WILDCARD and self.target == WILDCARD:
            raise DefinitionError(
                "a transition needs a concrete target; '*' is only valid as a source"
            )
        for attr in ("guard", "action"):
            fn = getattr(self, attr)
            if fn is not None and not callable(fn):
                raise DefinitionError(
                    f"transition {attr} must be callable or None, "
                    f"got {type(fn).__name__}"
                )

    def describe(self) -> str:
        """Human-readable edge, used in error messages."""
        text = f"{self.source} --{self.event}--> {self.target}"
        if self.guard is not None:
            text += f" [{_callable_name(self.guard)}]"
        return text


def _callable_name(fn: Callable[..., Any]) -> str:
    name = getattr(fn, "__name__", None)
    if not name or name == "<lambda>":
        return "guard"
    return name


class StateMachine:
    """A deterministic machine: one state, a fixed set of edges, no surprises.

    Parameters
    ----------
    initial:
        The state the machine starts in. Added to ``states`` when the caller
        does not pass an explicit list.
    states:
        Every state name. Omit it to infer the states from ``initial`` and the
        transitions. Unknown names in a transition are rejected either way.
    transitions:
        ``Transition`` objects, ``(source, event, target)`` tuples,
        ``(source, event, target, guard)`` tuples, or mappings with those keys.
        At most one transition may exist per ``(source, event)`` pair — this is
        what makes the machine deterministic.
    on_enter, on_exit:
        Optional ``{state: callable}`` hooks, each called with the record.
    name:
        Used in ``repr`` and in the Mermaid diagram header.

    Firing an event runs, in order: the guard, the source's ``on_exit`` hook,
    the state change, the transition's ``action``, then the target's
    ``on_enter`` hook. The transition is added to ``history`` right after the
    state changes, so an action that raises still leaves an accurate history.
    """

    def __init__(
        self,
        initial: str,
        states: Optional[Iterable[str]] = None,
        transitions: Iterable[Any] = (),
        *,
        on_enter: Optional[Mapping[str, Action]] = None,
        on_exit: Optional[Mapping[str, Action]] = None,
        name: str = "machine",
    ) -> None:
        if not isinstance(initial, str) or not initial.strip():
            raise DefinitionError(f"initial state must be a non-empty string, got {initial!r}")
        if not isinstance(name, str) or not name.strip():
            raise DefinitionError(f"name must be a non-empty string, got {name!r}")

        self._name = name
        self._initial = initial
        self._transitions: Tuple[Transition, ...] = tuple(
            _as_transition(item) for item in transitions
        )

        if states is None:
            derived = [initial]
            for tr in self._transitions:
                for candidate in (tr.source, tr.target):
                    if candidate != WILDCARD and candidate not in derived:
                        derived.append(candidate)
            self._states: Tuple[str, ...] = tuple(derived)
        else:
            self._states = tuple(states)
            self._check_states()

        self._validate()

        self._index: dict = {}
        for tr in self._transitions:
            self._index[(tr.source, tr.event)] = tr

        self._on_enter = dict(on_enter or {})
        self._on_exit = dict(on_exit or {})
        self._check_hooks()

        self._state = initial
        self._history: list = []

    # ------------------------------------------------------------------ setup

    def _check_states(self) -> None:
        if not self._states:
            raise DefinitionError("states must not be empty")
        seen = set()
        for state in self._states:
            if not isinstance(state, str) or not state.strip():
                raise DefinitionError(
                    f"every state must be a non-empty string, got {state!r}"
                )
            if state == WILDCARD:
                raise DefinitionError(
                    f"{WILDCARD!r} is reserved for wildcard transitions and cannot be a state"
                )
            if state in seen:
                raise DefinitionError(f"duplicate state {state!r}")
            seen.add(state)

    def _validate(self) -> None:
        known = set(self._states)
        if self._initial not in known:
            raise DefinitionError(
                f"initial state {self._initial!r} is not a declared state; "
                f"known states: {sorted(known)}"
            )
        seen: dict = {}
        for tr in self._transitions:
            if tr.source != WILDCARD and tr.source not in known:
                raise DefinitionError(
                    f"transition source {tr.source!r} is not a declared state "
                    f"(from {tr.describe()})"
                )
            if tr.target not in known:
                raise DefinitionError(
                    f"transition target {tr.target!r} is not a declared state "
                    f"(from {tr.describe()})"
                )
            key = (tr.source, tr.event)
            if key in seen:
                raise DefinitionError(
                    f"two transitions handle event {tr.event!r} from state "
                    f"{tr.source!r}; a deterministic machine allows one "
                    f"({seen[key].describe()} and {tr.describe()})"
                )
            seen[key] = tr

    def _check_hooks(self) -> None:
        for kind, hooks in (("on_enter", self._on_enter), ("on_exit", self._on_exit)):
            for state, hook in hooks.items():
                if state not in self._states:
                    raise DefinitionError(
                        f"{kind} hook for unknown state {state!r}"
                    )
                if not callable(hook):
                    raise DefinitionError(
                        f"{kind} hook for {state!r} must be callable, "
                        f"got {type(hook).__name__}"
                    )

    # ------------------------------------------------------------------ state

    @property
    def name(self) -> str:
        return self._name

    @property
    def initial(self) -> str:
        return self._initial

    @property
    def current(self) -> str:
        """The state the machine is in right now."""
        return self._state

    @property
    def states(self) -> Tuple[str, ...]:
        return self._states

    @property
    def transitions(self) -> Tuple[Transition, ...]:
        return self._transitions

    @property
    def history(self) -> Tuple[TransitionRecord, ...]:
        """Every fired transition, oldest first."""
        return tuple(self._history)

    def __repr__(self) -> str:
        return (
            f"StateMachine(name={self._name!r}, current={self._state!r}, "
            f"states={len(self._states)}, transitions={len(self._transitions)})"
        )

    # ----------------------------------------------------------------- events

    def _find(self, event: str, state: Optional[str] = None) -> Optional[Transition]:
        state = self._state if state is None else state
        tr = self._index.get((state, event))
        if tr is not None:
            return tr
        return self._index.get((WILDCARD, event))

    def _record(self, tr: Transition, payload: Mapping[str, Any]) -> TransitionRecord:
        return TransitionRecord(
            source=self._state,
            event=tr.event,
            target=tr.target,
            payload=payload,
            index=0,
        )

    def can(self, event: str, payload: Optional[Mapping[str, Any]] = None) -> bool:
        """``True`` if ``event`` may be fired from the current state right now.

        Checks the guard too. A guard that raises is *not* swallowed: a
        predicate that blows up is a bug in the predicate, not a "no".
        """
        tr = self._find(event)
        if tr is None:
            return False
        if tr.guard is None:
            return True
        return bool(tr.guard(self._record(tr, _payload(payload))))

    def allowed_events(self, payload: Optional[Mapping[str, Any]] = None) -> Tuple[str, ...]:
        """Every event fireable from the current state, in declaration order."""
        allowed = []
        for tr in self._transitions:
            if tr.source not in (self._state, WILDCARD):
                continue
            if tr.event in allowed:
                continue
            if tr.guard is not None and not bool(tr.guard(self._record(tr, _payload(payload)))):
                continue
            allowed.append(tr.event)
        return tuple(allowed)

    @property
    def events(self) -> Tuple[str, ...]:
        """Every event name the machine knows about, in declaration order."""
        out: list = []
        for tr in self._transitions:
            if tr.event not in out:
                out.append(tr.event)
        return tuple(out)

    def fire(self, event: str, payload: Optional[Mapping[str, Any]] = None) -> str:
        """Apply ``event`` and return the new state.

        Raises :class:`TransitionError` if the event is unknown, not available
        from here, or blocked by its guard. The error message lists what *is*
        available, because that is the question the caller actually has.
        """
        if not isinstance(event, str):
            raise TransitionError(f"event must be a string, got {type(event).__name__}")
        tr = self._find(event)
        if tr is None:
            raise TransitionError(
                f"event {event!r} is not defined from state {self._state!r}; "
                f"allowed: {list(self.allowed_events(payload))}"
            )

        data = _payload(payload)
        record = self._record(tr, data)

        if tr.guard is not None and not bool(tr.guard(record)):
            raise TransitionError(
                f"guard {_callable_name(tr.guard)} blocked event {event!r} "
                f"from state {self._state!r}"
            )

        exit_hook = self._on_exit.get(self._state)
        if exit_hook is not None:
            exit_hook(record)

        self._state = tr.target
        fired = TransitionRecord(
            source=record.source,
            event=record.event,
            target=record.target,
            payload=data,
            index=len(self._history) + 1,
        )
        self._history.append(fired)

        if tr.action is not None:
            tr.action(fired)
        enter_hook = self._on_enter.get(self._state)
        if enter_hook is not None:
            enter_hook(fired)
        return self._state

    def reset(self, state: Optional[str] = None) -> str:
        """Return to ``state`` (default: the initial state) and clear history."""
        target = self._initial if state is None else state
        if target not in self._states:
            raise DefinitionError(
                f"cannot reset to {target!r}; known states: {sorted(self._states)}"
            )
        self._state = target
        self._history.clear()
        return self._state

    # ------------------------------------------------------------- analysis

    def terminal_states(self) -> Tuple[str, ...]:
        """States with no outgoing transition — the machine can go no further."""
        leaving = {tr.source for tr in self._transitions}
        if WILDCARD in leaving:
            return ()
        return tuple(s for s in self._states if s not in leaving)

    def reachable_states(self) -> Tuple[str, ...]:
        """States reachable from ``initial``, in declaration order."""
        seen = {self._initial}
        queue = [self._initial]
        while queue:
            state = queue.pop(0)
            for tr in self._transitions:
                if tr.source not in (state, WILDCARD):
                    continue
                if tr.target not in seen:
                    seen.add(tr.target)
                    queue.append(tr.target)
        return tuple(s for s in self._states if s in seen)

    def unreachable_states(self) -> Tuple[str, ...]:
        """Declared states no path from ``initial`` can enter — usually a typo."""
        reachable = set(self.reachable_states())
        return tuple(s for s in self._states if s not in reachable)

    def to_mermaid(self) -> str:
        """Render a ``stateDiagram-v2`` block that matches the machine.

        Wildcard transitions are expanded into one edge per state that has no
        more specific handler for that event, which is what the machine
        actually does; Mermaid has no "from anywhere" edge.
        """
        lines = ["stateDiagram-v2", f"    [*] --> {self._initial}"]
        for tr in self._transitions:
            if tr.source == WILDCARD:
                for state in self._states:
                    if (state, tr.event) in self._index:
                        continue
                    lines.append(f"    {state} --> {tr.target}: {_edge_label(tr)}")
            else:
                lines.append(f"    {tr.source} --> {tr.target}: {_edge_label(tr)}")
        for state in self.terminal_states():
            lines.append(f"    {state} --> [*]")
        return "\n".join(lines)


def _edge_label(tr: Transition) -> str:
    label = tr.event if tr.label is None else f"{tr.event} / {tr.label}"
    if tr.guard is not None:
        label += f" [{_callable_name(tr.guard)}]"
    return label


def _payload(payload: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, Mapping):
        raise StateMachineError(
            f"payload must be a mapping or None, got {type(payload).__name__}"
        )
    return payload
