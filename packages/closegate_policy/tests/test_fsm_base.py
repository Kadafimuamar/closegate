"""StateMachine + Transition + Invariant primitives."""

from __future__ import annotations

import pytest
from closegate_policy.fsm.base import (
    Invariant,
    InvariantViolation,
    StateMachine,
    Transition,
    TransitionError,
    reachable_states,
)
from closegate_policy.tiers import Tier


def _toy_fsm() -> StateMachine:
    """A minimal 3-state FSM used across the base tests."""
    return StateMachine(
        name="toy",
        states=frozenset({"DRAFT", "PUBLISHED", "ARCHIVED"}),
        terminal=frozenset({"ARCHIVED"}),
        transitions=[
            Transition("DRAFT", "PUBLISHED", "publish", tier=Tier.T1),
            Transition("PUBLISHED", "DRAFT", "unpublish", tier=Tier.T1),
            Transition(
                "PUBLISHED", "ARCHIVED", "archive", tier=Tier.T2, requires_distinct_actor=True
            ),
        ],
    )


# --- Construction-time validation --------------------------------------------


def test_states_required():
    with pytest.raises(ValueError, match="at least one state"):
        StateMachine(name="x", states=frozenset(), terminal=frozenset(), transitions=[])


def test_terminal_must_be_subset_of_states():
    with pytest.raises(ValueError, match="terminal states .* not in states"):
        StateMachine(
            name="x",
            states=frozenset({"A"}),
            terminal=frozenset({"B"}),  # B not in states
            transitions=[],
        )


def test_transition_from_unknown_state():
    with pytest.raises(ValueError, match="from_state .* not in declared"):
        StateMachine(
            name="x",
            states=frozenset({"A", "B"}),
            terminal=frozenset(),
            transitions=[Transition("UNKNOWN", "B", "go", tier=Tier.T0)],
        )


def test_transition_to_unknown_state():
    with pytest.raises(ValueError, match="to_state .* not in declared"):
        StateMachine(
            name="x",
            states=frozenset({"A", "B"}),
            terminal=frozenset(),
            transitions=[Transition("A", "UNKNOWN", "go", tier=Tier.T0)],
        )


def test_no_transitions_from_terminal():
    """A transition leaving a terminal state is rejected at construction."""
    with pytest.raises(InvariantViolation, match="cannot leave terminal"):
        StateMachine(
            name="x",
            states=frozenset({"A", "B"}),
            terminal=frozenset({"A"}),
            transitions=[Transition("A", "B", "escape", tier=Tier.T0)],
        )


def test_duplicate_transition_name_from_same_state():
    with pytest.raises(ValueError, match="duplicate transition"):
        StateMachine(
            name="x",
            states=frozenset({"A", "B", "C"}),
            terminal=frozenset(),
            transitions=[
                Transition("A", "B", "go", tier=Tier.T0),
                Transition("A", "C", "go", tier=Tier.T0),  # same name
            ],
        )


def test_construction_invariants_run():
    """A custom failing invariant fails construction."""
    always_false = Invariant(name="x", check=lambda sm, s, t: False)
    with pytest.raises(InvariantViolation, match="invariant 'x' failed"):
        StateMachine(
            name="x",
            states=frozenset({"A"}),
            terminal=frozenset(),
            transitions=[],
            invariants=[always_false],
        )


# --- Introspection -----------------------------------------------------------


def test_is_terminal():
    fsm = _toy_fsm()
    assert fsm.is_terminal("ARCHIVED")
    assert not fsm.is_terminal("DRAFT")


def test_transitions_from_returns_list():
    fsm = _toy_fsm()
    out = fsm.transitions_from("PUBLISHED")
    assert {t.name for t in out} == {"unpublish", "archive"}
    # Mutation does not affect internal state.
    out.clear()
    assert len(fsm.transitions_from("PUBLISHED")) == 2


def test_find_returns_transition():
    fsm = _toy_fsm()
    t = fsm.find("DRAFT", "publish")
    assert t.to_state == "PUBLISHED"


def test_find_unknown_raises_with_helpful_message():
    fsm = _toy_fsm()
    with pytest.raises(TransitionError, match="available:"):
        fsm.find("DRAFT", "nope")


# --- Runtime transition() ---------------------------------------------------


def test_transition_happy_path():
    fsm = _toy_fsm()
    t = fsm.transition(from_state="DRAFT", name="publish", actor_id="alice")
    assert t.to_state == "PUBLISHED"


def test_transition_unknown_raises():
    fsm = _toy_fsm()
    with pytest.raises(TransitionError):
        fsm.transition(from_state="DRAFT", name="archive", actor_id="alice")


def test_transition_distinct_actor_enforced():
    fsm = _toy_fsm()
    # archive requires distinct actor (SoD)
    with pytest.raises(TransitionError, match="SoD"):
        fsm.transition(
            from_state="PUBLISHED",
            name="archive",
            actor_id="alice",
            previous_actor_id="alice",
        )
    # different actor — works
    t = fsm.transition(
        from_state="PUBLISHED",
        name="archive",
        actor_id="bob",
        previous_actor_id="alice",
    )
    assert t.to_state == "ARCHIVED"


def test_only_originator_enforced():
    fsm = StateMachine(
        name="own",
        states=frozenset({"A", "B"}),
        terminal=frozenset({"B"}),
        transitions=[Transition("A", "B", "withdraw", tier=Tier.T1, only_originator=True)],
    )
    with pytest.raises(TransitionError, match="only_originator"):
        fsm.transition(from_state="A", name="withdraw", actor_id="bob", originator_id="alice")
    # originator can fire it
    fsm.transition(from_state="A", name="withdraw", actor_id="alice", originator_id="alice")


def test_system_only_enforced():
    fsm = StateMachine(
        name="sys",
        states=frozenset({"A", "B"}),
        terminal=frozenset({"B"}),
        transitions=[Transition("A", "B", "expire", tier=Tier.T0, system_only=True)],
    )
    with pytest.raises(TransitionError, match="system_only"):
        fsm.transition(from_state="A", name="expire", actor_id="alice")
    # system actor — works
    fsm.transition(from_state="A", name="expire", actor_id="system", is_system=True)


def test_distinct_human_requires_human_kind():
    fsm = StateMachine(
        name="dual",
        states=frozenset({"A", "B"}),
        terminal=frozenset({"B"}),
        transitions=[Transition("A", "B", "approve", tier=Tier.T3, requires_distinct_human=True)],
    )
    # LLM actor cannot fire a dual-human transition
    with pytest.raises(TransitionError, match="requires a human"):
        fsm.transition(
            from_state="A",
            name="approve",
            actor_id="llm:1",
            actor_kind="llm",
            previous_actor_id="alice",
        )
    # Same human twice — rejected
    with pytest.raises(TransitionError, match="distinct human"):
        fsm.transition(
            from_state="A",
            name="approve",
            actor_id="alice",
            actor_kind="human",
            previous_actor_id="alice",
        )
    # Two distinct humans — allowed
    fsm.transition(
        from_state="A",
        name="approve",
        actor_id="bob",
        actor_kind="human",
        previous_actor_id="alice",
    )


def test_distinct_actor_requires_previous_actor_id():
    fsm = _toy_fsm()
    with pytest.raises(TransitionError, match="previous_actor_id is required"):
        fsm.transition(from_state="PUBLISHED", name="archive", actor_id="bob")


def test_distinct_originator_requires_originator_id():
    fsm = StateMachine(
        name="pay",
        states=frozenset({"A", "B"}),
        terminal=frozenset({"B"}),
        transitions=[
            Transition("A", "B", "submit", tier=Tier.T2, requires_distinct_originator=True)
        ],
    )
    with pytest.raises(TransitionError, match="originator_id is required"):
        fsm.transition(from_state="A", name="submit", actor_id="bob")


def test_distinct_human_requires_previous_actor_id():
    fsm = StateMachine(
        name="dual",
        states=frozenset({"A", "B"}),
        terminal=frozenset({"B"}),
        transitions=[Transition("A", "B", "approve", tier=Tier.T3, requires_distinct_human=True)],
    )
    with pytest.raises(TransitionError, match="previous_actor_id is required"):
        fsm.transition(
            from_state="A",
            name="approve",
            actor_id="bob",
            actor_kind="human",
        )


# --- Reachability helper ----------------------------------------------------


def test_reachable_states():
    fsm = _toy_fsm()
    assert reachable_states(fsm, initial=["DRAFT"]) == {"DRAFT", "PUBLISHED", "ARCHIVED"}
    assert reachable_states(fsm, initial=["ARCHIVED"]) == {"ARCHIVED"}
