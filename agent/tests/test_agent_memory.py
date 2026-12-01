"""Tests for workspace-scoped agent memory."""

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent.memory import ActionEntry, AgentStore, Proposal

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
        self.assertEqual(admit("alice", NOW + timedelta(seconds=20), limits), 40)
        self.assertIsNone(admit("bob", NOW, limits))
        self.assertIsNone(admit("alice", NOW + timedelta(seconds=61), limits))
        later = NOW + timedelta(minutes=5)
        wait = admit("alice", later, limits)
        self.assertEqual(wait, 86_400 - 300)
        tomorrow = NOW + timedelta(days=1, seconds=1)
        self.assertIsNone(admit("alice", tomorrow, limits))

    def test_clear_removes_only_the_owner(self) -> None:
        """Clearing memory deletes every agent table row for one owner."""
        for owner in ("alice", "bob"):
            self.store.add_message(owner, "t", "user", "hi", NOW)
            self.store.add_decision(owner, "t", "plan", "kept", NOW)
        self.store.clear("alice")
        self.assertEqual(self.store.messages("alice"), [])
        self.assertEqual(self.store.recent_decisions("alice"), [])
        self.assertEqual(len(self.store.messages("bob")), 1)
