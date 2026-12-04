"""Tests for workspace-scoped agent memory."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent.memory import ActionEntry, ActionKind, AgentStore, Proposal, Refusal
from agent.sources import Citation

NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)


class AgentStoreTests(unittest.TestCase):
    """Each owner sees only their own messages, log, decisions and proposals."""

    def setUp(self) -> None:
        """Open a store in a temporary directory."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = AgentStore(Path(folder.name) / "agent.sqlite3")

    def test_messages_are_ordered_limited_and_isolated(self) -> None:
        """Recent messages return oldest first, per owner."""
        for index in range(4):
            self.store.add_message(
                "alice",
                f"t{index}",
                "user",
                f"m{index}",
                NOW + timedelta(seconds=index),
            )
        self.store.add_message("bob", "b", "user", "secret", NOW)
        recent = self.store.messages("alice", limit=2)
        self.assertEqual([m.content for m in recent], ["m2", "m3"])
        self.assertEqual([m.content for m in self.store.messages("bob")], ["secret"])

    def test_assistant_citations_round_trip_and_default_empty(self) -> None:
        """Validated quotes come back with their message, per owner."""
        cited = Citation(
            source="s.pdf", page=2, course="COMS 4995", quote="10% per day"
        )
        self.store.add_message("alice", "t", "user", "late?", NOW)
        self.store.add_answer("alice", "t", "Yes.", NOW, [cited])
        user, assistant = self.store.messages("alice")
        self.assertEqual((user.citations, assistant.citations), ([], [cited]))

    def test_old_database_without_citations_column_is_upgraded(self) -> None:
        """A database made before citations were stored keeps its messages."""
        with closing(sqlite3.connect(self.store.path)) as old, old:
            old.execute(
                "CREATE TABLE agent_messages (owner TEXT NOT NULL, turn TEXT NOT NULL,"
                " role TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL)"
            )
            old.execute(
                "INSERT INTO agent_messages VALUES ('alice','t','user','hi',?)",
                (NOW.isoformat(),),
            )
        self.store.add_message("alice", "t", "assistant", "ok", NOW)
        self.assertEqual(
            [m.content for m in self.store.messages("alice")], ["hi", "ok"]
        )

    def test_actions_round_trip(self) -> None:
        """Action-log entries keep their fields."""
        entry = ActionEntry(
            turn="t",
            kind="tool",
            name="generate_plan",
            status="ok",
            summary="drafted",
            created=NOW,
        )
        self.store.add_action("alice", entry)
        self.assertEqual(self.store.actions("alice"), [entry])
        self.assertEqual(self.store.actions("bob"), [])

    def test_decision_search_is_ranked_literal_and_isolated(self) -> None:
        """Search quotes words, ignores FTS syntax and never crosses owners."""
        self.store.add_decision("alice", "t1", "plan", "Lost Thursday evening", NOW)
        self.store.add_decision("alice", "t2", "plan", "Lab report replanned", NOW)
        self.store.add_decision("bob", "t3", "plan", "Thursday evening secret", NOW)
        found = self.store.search_decisions("alice", "thursday NEAR(evening)")
        self.assertEqual([d.text for d in found], ["Lost Thursday evening"])
        self.assertEqual(self.store.search_decisions("alice", "!!!"), [])
        self.assertEqual(
            [d.text for d in self.store.recent_decisions("alice")],
            ["Lab report replanned", "Lost Thursday evening"],
        )

    def test_decision_search_ors_words_with_a_relevance_floor(self) -> None:
        """A partial phrase finds its decision; unrelated or filler text finds none."""
        self.store.add_decision("alice", "t1", "plan", "Lost Thursday evening", NOW)
        self.store.add_decision("alice", "t2", "plan", "Lab report replanned", NOW)
        # One filler-heavy message still finds the decision it shares words with.
        found = self.store.search_decisions("alice", "what about my Thursday evening")
        self.assertEqual([d.turn for d in found], ["t1"])
        # The decision sharing more words ranks first; a lone shared word of
        # three is below the floor.
        found = self.store.search_decisions("alice", "lab report evening")
        self.assertEqual([d.turn for d in found], ["t2"])
        found = self.store.search_decisions("alice", "lab evening")
        self.assertEqual({d.turn for d in found}, {"t1", "t2"})
        # One weak word among many, and filler only, stay below the floor.
        self.assertEqual(
            self.store.search_decisions("alice", "internship visa evening taxes"), []
        )
        self.assertEqual(self.store.search_decisions("alice", "what did I say"), [])

    def test_decision_search_stems_word_forms(self) -> None:
        """'Sunday' finds 'Sundays' and 'restriction' finds 'restricted'."""
        self.store.add_decision("alice", "t1", "plan", "Keep Sundays free", NOW)
        self.store.add_decision("alice", "t2", "plan", "Evenings are restricted", NOW)
        self.assertEqual(
            [d.turn for d in self.store.search_decisions("alice", "Sunday")], ["t1"]
        )
        self.assertEqual(
            [d.turn for d in self.store.search_decisions("alice", "restriction")],
            ["t2"],
        )

    def test_proposals_settle_once(self) -> None:
        """A pending proposal can be applied or dismissed exactly once."""
        proposal = self.store.add_proposal(
            "alice",
            Proposal(
                turn="t",
                kind="log_progress",
                summary="Log 30 minutes",
                payload={"minutes": 30},
                created=NOW,
            ),
        )
        self.assertEqual(self.store.proposal("alice", proposal.id), proposal)
        self.assertIsNone(self.store.proposal("bob", proposal.id))
        self.assertEqual(self.store.proposals("alice"), [proposal])
        self.assertFalse(self.store.claim_proposal("bob", proposal.id))
        self.assertTrue(self.store.claim_proposal("alice", proposal.id))
        self.assertFalse(self.store.claim_proposal("alice", proposal.id))
        self.assertFalse(self.store.dismiss_proposal("alice", proposal.id))
        self.assertTrue(self.store.release_proposal("alice", proposal.id))
        self.assertTrue(self.store.claim_proposal("alice", proposal.id))
        self.assertTrue(self.store.finish_proposal("alice", proposal.id))
        self.assertFalse(self.store.release_proposal("alice", proposal.id))
        self.assertFalse(self.store.dismiss_proposal("alice", proposal.id))
        self.assertEqual(self.store.proposals("alice"), [])
        applied = self.store.proposals("alice", "applied")
        self.assertEqual(applied[0].status, "applied")

    def test_long_summaries_are_truncated(self) -> None:
        """Display summaries over the limit are shortened, not rejected."""
        proposal = Proposal(
            turn="t", kind="k", summary="x" * 900, payload={}, created=NOW
        )
        self.assertEqual(len(proposal.summary), 500)
        self.assertTrue(proposal.summary.endswith("…"))

    def test_turn_admission_enforces_every_window(self) -> None:
        """Turns are admitted until a window is full, then the wait is reported."""
        limits = ((timedelta(minutes=1), 2), (timedelta(days=1), 3))
        admit = self.store.admit_turn
        self.assertIsNone(admit("alice", NOW, limits))
        self.assertIsNone(admit("alice", NOW + timedelta(seconds=10), limits))
        self.assertEqual(
            admit("alice", NOW + timedelta(seconds=20), limits), Refusal(40, False)
        )
        self.assertIsNone(admit("bob", NOW, limits))
        self.assertIsNone(admit("alice", NOW + timedelta(seconds=61), limits))
        later = NOW + timedelta(minutes=5)
        wait = admit("alice", later, limits)
        self.assertEqual(wait, Refusal(86_400 - 300, False))
        tomorrow = NOW + timedelta(days=1, seconds=1)
        self.assertIsNone(admit("alice", tomorrow, limits))

    def proposal(self, kind: str = "update_task", task: str = "t1") -> Proposal:
        """Build a pending proposal for one task."""
        return Proposal(
            turn="t",
            kind=kind,
            summary=f"{kind} {task}",
            payload={"task_id": task},
            created=NOW,
        )

    def test_newer_proposals_supersede_older_ones_for_the_same_task(self) -> None:
        """Only pending proposals of the same kind and task are dismissed."""
        first = self.store.add_proposal("alice", self.proposal())
        other_task = self.store.add_proposal("alice", self.proposal(task="t2"))
        other_kind = self.store.add_proposal("alice", self.proposal("log_progress"))
        bobs = self.store.add_proposal("bob", self.proposal())
        newer = self.store.add_proposal("alice", self.proposal())
        superseded = self.store.supersede("alice", newer)
        self.assertEqual([p.id for p in superseded], [first.id])
        pending = {p.id for p in self.store.proposals("alice")}
        self.assertEqual(pending, {other_task.id, other_kind.id, newer.id})
        self.assertEqual(self.store.proposals("bob")[0].id, bobs.id)
        constraint = self.store.add_proposal(
            "alice",
            Proposal(
                turn="t", kind="set_constraints", summary="x", payload={}, created=NOW
            ),
        )
        self.assertEqual(self.store.supersede("alice", constraint), [])

    def test_progress_proposals_add_up_and_never_supersede(self) -> None:
        """Two pending progress logs for one task both stay pending."""
        monday = self.store.add_proposal(
            "alice",
            Proposal(
                turn="t1",
                kind="log_progress",
                summary="Log 30",
                payload={"task_id": "t1", "minutes": 30},
                created=NOW,
            ),
        )
        tuesday = self.store.add_proposal(
            "alice",
            Proposal(
                turn="t2",
                kind="log_progress",
                summary="Log 45",
                payload={"task_id": "t1", "minutes": 45},
                created=NOW,
            ),
        )
        self.assertEqual(self.store.supersede("alice", tuesday), [])
        pending = {p.id for p in self.store.proposals("alice")}
        self.assertEqual(pending, {monday.id, tuesday.id})

    def test_task_updates_supersede_only_what_they_replace(self) -> None:
        """A newer edit dismisses an older one only if it changes every field."""

        def update(**fields: object) -> Proposal:
            return self.store.add_proposal(
                "alice",
                Proposal(
                    turn="t",
                    kind="update_task",
                    summary=str(fields),
                    payload={"task_id": "t1", **fields},
                    created=NOW,
                ),
            )

        estimate = update(total_minutes=120)
        deadline = update(due_local="2026-12-04T17:00")
        # A deadline change leaves the separate estimate change pending.
        self.assertEqual(self.store.supersede("alice", deadline), [])
        both = update(total_minutes=150, due_local="2026-12-05T17:00")
        replaced = self.store.supersede("alice", both)
        self.assertEqual({p.id for p in replaced}, {estimate.id, deadline.id})
        # A narrower edit never drops a field the older proposal also changes.
        narrower = update(total_minutes=180)
        self.assertEqual(self.store.supersede("alice", narrower), [])
        pending = {p.id for p in self.store.proposals("alice")}
        self.assertEqual(pending, {both.id, narrower.id})

    def test_seen_findings_are_reported_once_per_owner(self) -> None:
        """Only items not seen before come back, per owner, until cleared."""
        self.assertEqual(self.store.first_sightings("alice", ["a", "b"]), ["a", "b"])
        self.assertEqual(self.store.first_sightings("alice", ["b", "c"]), ["c"])
        self.assertEqual(self.store.first_sightings("bob", ["a"]), ["a"])
        self.store.clear("alice")
        self.assertEqual(self.store.first_sightings("alice", ["a"]), ["a"])

    def test_global_daily_turn_cap_spans_owners(self) -> None:
        """A server-wide limit counts every owner's turns together."""
        cap = ((timedelta(days=1), 2),)
        limits = ((timedelta(minutes=1), 10),)
        admit = self.store.admit_turn
        self.assertIsNone(admit("alice", NOW, limits, global_limits=cap))
        self.assertIsNone(admit("bob", NOW, limits, global_limits=cap))
        wait = admit("carol", NOW + timedelta(hours=1), limits, global_limits=cap)
        self.assertEqual(wait, Refusal(86_400 - 3_600, True))
        # The refused turn used no slot of carol's own allowance.
        self.assertIsNone(admit("carol", NOW + timedelta(days=1, seconds=1), limits))

    def test_stale_claims_return_to_pending(self) -> None:
        """A proposal stuck in applying for over ten minutes is released."""
        proposal = self.store.add_proposal("alice", self.proposal())
        self.assertTrue(self.store.claim_proposal("alice", proposal.id, now=NOW))
        self.assertEqual(
            self.store.recover_stale_claims("alice", NOW + timedelta(minutes=9)), 0
        )
        self.assertEqual(self.store.proposals("alice"), [])
        self.assertEqual(
            self.store.recover_stale_claims("bob", NOW + timedelta(minutes=11)), 0
        )
        self.assertEqual(
            self.store.recover_stale_claims("alice", NOW + timedelta(minutes=11)), 1
        )
        self.assertEqual(self.store.proposals("alice")[0].id, proposal.id)

    def test_legacy_databases_gain_the_claim_column(self) -> None:
        """A database created before claim times existed is migrated in place."""
        legacy = self.store.path.with_name("legacy.sqlite3")
        with closing(sqlite3.connect(legacy)) as database, database:
            database.execute(
                "CREATE TABLE agent_proposals (owner TEXT NOT NULL, id TEXT NOT NULL,"
                " turn TEXT NOT NULL, kind TEXT NOT NULL, summary TEXT NOT NULL,"
                " payload TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL,"
                " PRIMARY KEY (owner, id))"
            )
            database.execute(
                "INSERT INTO agent_proposals VALUES"
                " ('alice','p','t','update_task','s','{}','applying',?)",
                (NOW.isoformat(),),
            )
        store = AgentStore(legacy)
        self.assertEqual(store.recover_stale_claims("alice", NOW), 1)
        self.assertEqual(store.proposals("alice")[0].id, "p")

    def test_open_clarification_is_the_last_assistant_question(self) -> None:
        """The question is open only while it is the latest message."""
        self.assertIsNone(self.store.open_clarification("alice"))
        self.store.add_message("alice", "q", "user", "Add my essay", NOW)
        self.store.add_message("alice", "q", "assistant", "Dec 3 or 4?", NOW)
        self.assertIsNone(self.store.open_clarification("alice"))
        self.store.add_decision("alice", "q", "clarification", "Dec 3 or 4?", NOW)
        self.assertEqual(self.store.open_clarification("alice"), "Dec 3 or 4?")
        self.assertIsNone(self.store.open_clarification("bob"))
        self.store.add_message("alice", "a", "user", "Dec 4", NOW)
        self.assertIsNone(self.store.open_clarification("alice"))

    def test_flagged_turns_are_listed_per_owner(self) -> None:
        """Turns with guardrail entries are found for one owner only."""
        entries: tuple[tuple[str, str, ActionKind], ...] = (
            ("alice", "t1", "guardrail"),
            ("alice", "t2", "tool"),
            ("bob", "t3", "guardrail"),
        )
        for owner, turn, kind in entries:
            self.store.add_action(
                owner,
                ActionEntry(
                    turn=turn,
                    kind=kind,
                    name="x",
                    status="flagged" if kind == "guardrail" else "ok",
                    summary="s",
                    created=NOW,
                ),
            )
        self.assertEqual(self.store.flagged_turns("alice"), {"t1"})

    def test_clear_removes_only_the_owner(self) -> None:
        """Clearing memory deletes every agent table row for one owner."""
        for owner in ("alice", "bob"):
            self.store.add_message(owner, "t", "user", "hi", NOW)
            self.store.add_decision(owner, "t", "plan", "kept", NOW)
        self.store.clear("alice")
        self.assertEqual(self.store.messages("alice"), [])
        self.assertEqual(self.store.recent_decisions("alice"), [])
        self.assertEqual(len(self.store.messages("bob")), 1)
