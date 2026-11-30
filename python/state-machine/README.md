# state-machine

A deterministic finite state machine: declare the states and the edges between
them once, then ask *may this event happen?* and *make it happen*. Standard
library only — no dependency, no metaclass magic, no `eval`.

It earns its place over a dict of dicts by carrying three things a hand-written
machine always ends up needing: **guards** (a predicate that can refuse an
event), **hooks with a defined order**, and **diagnostics** that catch a state
nothing can enter and a diagram that stopped matching the code.

```python
from state_machine import StateMachine, Transition

def refundable(record):
    return record.get("days_since_payment", 999) <= 7

sm = StateMachine(
    initial="draft",
    transitions=[
        ("draft", "submit", "review"),
        ("review", "approve", "published"),
        Transition("published", "refund", "refunded", guard=refundable),
        Transition("*", "cancel", "cancelled"),      # allowed from anywhere
    ],
)

sm.fire("submit")                                  # 'review'
sm.fire("approve")                                 # 'published'
sm.can("refund", {"days_since_payment": 3})        # True
sm.fire("refund", {"days_since_payment": 30})      # TransitionError: guard blocked
sm.to_mermaid()                                    # stateDiagram-v2, generated
```

## API

| Name | Purpose |
| --- | --- |
| `StateMachine(initial, states=None, transitions=(), *, on_enter=None, on_exit=None, name="machine")` | Build and validate. `states` is inferred from the transitions when omitted. |
| `sm.current` | The state right now. |
| `sm.fire(event, payload=None)` | Apply the event, return the new state. Raises `TransitionError` if it cannot happen. |
| `sm.can(event, payload=None)` | `True` if the event would be accepted from here. Runs the guard, changes nothing. |
| `sm.allowed_events(payload=None)` | Every event fireable from here, in declaration order. |
| `sm.events`, `sm.states`, `sm.transitions`, `sm.initial`, `sm.name` | What the machine is made of. |
| `sm.history` | Immutable tuple of `TransitionRecord`s, oldest first. |
| `sm.reset(state=None)` | Back to `initial` (or `state`) with an empty history. Runs no hooks. |
| `sm.terminal_states()` | States with no outgoing edge. Empty if a wildcard edge exists. |
| `sm.reachable_states()` / `sm.unreachable_states()` | Walk the graph from `initial`. |
| `sm.to_mermaid()` | A `stateDiagram-v2` block that matches the machine. |
| `Transition(source, event, target, guard=None, action=None, label=None)` | One edge. A bare `(source, event, target)` tuple or a dict works too. |
| `TransitionRecord(source, event, target, payload, index=0)` | What guards, actions and hooks receive. `.get(key, default)` and `.is_self_transition`. |

Transitions may be given as `Transition` objects, `(source, event, target)`
tuples, `(source, event, target, guard)` tuples, or mappings with those keys.

## Errors

Everything raises `StateMachineError`, a `ValueError` subclass, so one `except`
covers a bad definition and a refused event alike:

- `DefinitionError` — the machine itself is wrong. Raised when it is built: an
  unknown state in a transition, an initial state that is not declared, a
  duplicate state, `"*"` used as a state, a hook for a state that does not
  exist, a non-callable guard, a wildcard edge with no concrete target.
- `TransitionError` — this event cannot happen from here: unknown event, event
  not available from the current state, or a guard that returned falsy.

The `TransitionError` message lists what *is* available, because that is the
question a caller actually has:

```
event 'ship' is not defined from state 'refunded'; allowed: ['cancel']
```

`can()` never raises for a normal "no" — but a guard that raises is not
swallowed. A predicate that blows up is a bug in the predicate, not a "no", and
`sm.current` and `sm.history` are untouched when it does.

## Determinism: one transition per `(state, event)`

Two edges handling the same event from the same state is a `DefinitionError`,
not a "first match wins". That is the whole point of a *deterministic* machine:
the state plus the event decides the next state, with nothing to guess at. The
same event from *different* states is of course fine, and so is a wildcard edge
alongside specific ones.

## Wildcard edges

A `source` of `"*"` matches every state. When a specific edge exists for the
same `(state, event)`, the specific one wins:

```python
StateMachine(initial="a", transitions=[("*", "go", "generic"), ("a", "go", "specific")])
# fire("go") from "a" -> "specific"; from anywhere else -> "generic"
```

A wildcard is literal, and that has one consequence worth knowing: it also
covers its own target. From `cancelled`, a wildcard `cancel` edge is a
self-transition, so `fire("cancel")` succeeds and records a no-op. When that is
wrong — usually it is — guard the wildcard on `record.source`:

```python
Transition("*", "cancel", "cancelled",
           guard=lambda record: record.source not in ("cancelled", "refunded"))
```

Now a finished order refuses to be cancelled twice. `to_mermaid()` still draws
the edge, guard and all, because the edge exists; the guard is what refuses it.

## Guards

A guard is `callable(record) -> truthy`. It runs *before* anything changes, so a
guard that returns falsy leaves the state and the history exactly as they were.

```python
def within_budget(record):
    return record.get("amount", 0) <= record.get("limit", 0)

Transition("review", "approve", "approved", guard=within_budget)
sm.fire("approve", {"amount": 9000, "limit": 5000})   # TransitionError
```

The record a guard sees carries `source`, `event`, `target` and `payload`, with
`index == 0` — nothing has been recorded yet. `record.source` is the real
current state even for a wildcard edge, which is what makes the guard above
work.

## Hooks and actions, in a defined order

Firing an event runs, in this order:

1. the guard (nothing changes if it says no);
2. the `on_exit` hook of the state being left;
3. the state change;
4. the transition's `action`;
5. the `on_enter` hook of the state being entered.

Each receives the same `TransitionRecord`. The record is added to `history` at
step 3, so an action or entry hook that raises still leaves an accurate history
and the new state in place. An `on_exit` hook that raises, by contrast, stops
the transition before it happens — which is the useful behaviour for a
"validate the outgoing order" hook.

```python
sm = StateMachine(
    initial="draft",
    transitions=[Transition("draft", "publish", "live", action=audit_log)],
    on_exit={"draft": snapshot_draft},
    on_enter={"live": purge_cache},
)
```

Callbacks take exactly one argument. Use `functools.partial` or a closure for
anything else.

## Diagrams

`to_mermaid()` emits a `stateDiagram-v2` block: the initial edge, one line per
transition with its event (and `/ label`, and `[guard_name]`), then a `--> [*]`
edge for every terminal state. Wildcards are expanded into one edge per state
that has no more specific handler, which is what the machine actually does —
Mermaid has no "from anywhere" edge.

Because the diagram is generated from the same data `fire()` uses, it cannot
drift from the code. Paste it into any Mermaid renderer, or into a README.

## What this does not do

- **No timers or async.** Events are fired by your code; scheduling belongs to
  a caller, not to the machine.
- **No persistence.** `history` is in memory. To resume a machine, construct it
  with the same transitions and `reset(state)` to where you left off.
- **No hierarchical states or parallel regions.** Flat states only; that is
  what keeps the validation and the diagram exact.
- **No automatic rollback.** A hook or action that raises leaves whatever it
  already did, by design — the machine reports the state it reached rather than
  pretending the event never happened.

## Layout

```
python/state-machine/
├── README.md
├── state_machine.py         # implementation
├── example.py               # runnable demo
├── conftest.py              # makes the module importable in tests
└── tests/
    ├── test_state_machine.py  # firing, guards, hooks, history, analysis, Mermaid
    └── test_definition.py     # the definition contract and its errors
```

## Run the demo

```bash
cd python/state-machine
python example.py
```

It walks an order lifecycle through a happy path, a guard saying no and then
yes, an event that is not available, a guarded wildcard cancel, `can()` versus
`allowed_events()`, machine health, a duplicate-edge definition error, and the
generated Mermaid diagram.

## Run the tests

```bash
cd python/state-machine
python -m pytest
```

105 tests: inference of states, every accepted transition form, firing and
self-transitions, guards (allow, block, payload, wildcard source, a raising
predicate, a guard's error message), hook order and the two failure modes, the
history contract, `can()` without side effects, `allowed_events()` under guards,
`reset`, terminal/reachable/unreachable analysis, Mermaid output including
wildcard expansion and guard labels, and the full definition contract —
malformed initial states, duplicate states, unknown sources and targets,
duplicate `(state, event)` pairs, bad tuple lengths, non-callable guards, hooks
for unknown states. `pytest` is needed only to run the suite.
