"""Version persistence and approval tests for the scheduling sidecar."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

from icalendar import Calendar

from scheduling.export import StoredPlanVersion, export_plan_ics
from scheduling.models import BusyInterval, ScheduleRequest, Session, Task, TimeInterval
from scheduling.plan_store import PlanStore
from scheduling.validation import Violation, ViolationCode


def instant(hour: int, minute: int = 0) -> datetime:
    """Build an instant on the workspace's fixture date."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class PlanStoreTests(unittest.TestCase):
    """Check immutable snapshots and workspace-bound approval transactions."""

    def setUp(self) -> None:
        """Create a temporary scheduling database and an eligible two-task plan."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "plans.sqlite3"
        self.store = PlanStore(self.path)
        self.owner = "workspace-a"
        self.request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone="America/New_York",
            now=instant(14, 30),
            tasks=(
                Task("lab", instant(16), 30),
                Task("essay", instant(16), 30, prerequisite_ids=("lab",)),
            ),
            busy=(BusyInterval(instant(15), instant(15, 30)),),
            study_windows=(TimeInterval(instant(14, 30), instant(16)),),
            daily_max_minutes=90,
            completed_sessions=(Session("old", instant(14), instant(14, 30)),),
        )
        self.sessions = (
            Session("lab", instant(14, 30), instant(15)),
            Session("essay", instant(15, 30), instant(16)),
        )

    def draft(self) -> StoredPlanVersion:
        """Save a validated draft using the same trusted workspace."""
        return self.store.create_draft(
            self.owner, self.request, self.sessions, titles={"lab": "Lab report"}
        )

    def test_draft_round_trips_after_reopening_the_database(self) -> None:
        """Recover the exact request, sessions, and title snapshot."""
        draft = self.draft()
        restored = PlanStore(self.path).get(self.owner, draft.version_id)
        self.assertEqual(restored, draft)
        self.assertIsNone(draft.approved_at)
        self.assertEqual(draft.request, self.request)
        self.assertEqual(draft.sessions, self.sessions)
        self.assertEqual(draft.titles, (("lab", "Lab report"),))

    def test_approval_and_export_apply_to_the_exact_saved_version(self) -> None:
        """A new draft keeps an earlier approval and needs its own approval."""
        first = self.draft()
        self.assertIsNone(self.store.latest_approved(self.owner))
        approved = self.store.approve(self.owner, first.version_id, instant(14, 31))
        second = self.draft()
        self.assertNotEqual(first.version_id, second.version_id)
        self.assertEqual(
            PlanStore(self.path).get(self.owner, first.version_id), approved
        )
        self.assertEqual(approved.approved_at, instant(14, 31))
        self.assertEqual(self.store.latest_approved(self.owner), approved)
        self.assertIsNone(self.store.latest_approved("workspace-b"))
        self.assertEqual(approved.sessions, first.sessions)
        exported = export_plan_ics(
            approved, owner=self.owner, version_id=first.version_id
        )
        self.assertEqual(len(Calendar.from_ical(exported).walk("VEVENT")), 2)
        with self.assertRaises(PermissionError):
            export_plan_ics(second, owner=self.owner, version_id=second.version_id)

    def test_missing_versions_are_indistinguishable_across_owners(self) -> None:
        """Only the matching workspace's records can be read or approved."""
        revision = self.draft().version_id
        self.assertIsNone(self.store.get("workspace-b", revision))
        self.assertIsNone(self.store.get(self.owner, "missing"))
        with self.assertRaises(LookupError):
            self.store.approve("workspace-b", revision, instant(14, 31))
        restored = self.store.get(self.owner, revision)
        self.assertIsNotNone(restored)
        assert restored is not None
        self.assertIsNone(restored.approved_at)

    def test_rejects_unscoped_and_invalid_drafts(self) -> None:
        """Require a trusted workspace and a complete, validated draft."""
        with self.assertRaisesRegex(ValueError, "workspace"):
            self.store.create_draft("", self.request, self.sessions, titles={})
        with self.assertRaisesRegex(ValueError, "validation"):
            self.store.create_draft(
                self.owner, self.request, self.sessions[:1], titles={}
            )

    def test_rejects_a_snapshot_inconsistent_with_its_stored_owner(self) -> None:
        """An incorrect index entry cannot expose another workspace's snapshot."""
        revision = self.draft().version_id
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute(
                "UPDATE plan_versions SET owner = ? WHERE owner = ? AND version_id = ?",
                ("workspace-b", self.owner, revision),
            )
        with self.assertRaisesRegex(ValueError, "identity"):
            self.store.get("workspace-b", revision)

    def test_revalidates_at_approval_and_leaves_the_draft_intact(self) -> None:
        """An unsuccessful approval leaves the persisted snapshot unapproved."""
        draft = self.draft()
        with (
            patch(
                "scheduling.plan_store.validate_schedule",
                return_value=(Violation(ViolationCode.BUSY, "lab"),),
            ),
            self.assertRaisesRegex(ValueError, "validation"),
        ):
            self.store.approve(self.owner, draft.version_id, instant(14, 31))
        self.assertEqual(self.store.get(self.owner, draft.version_id), draft)

    def test_concurrent_approval_retries_preserve_one_record(self) -> None:
        """Concurrent approval retries return the single committed timestamp."""
        revision = self.draft().version_id
        with ThreadPoolExecutor(max_workers=2) as executor:
            approvals = [
                executor.submit(
                    self.store.approve, self.owner, revision, instant(14, minute)
                )
                for minute in (31, 32)
            ]
            first, second = (approval.result() for approval in approvals)
        self.assertEqual(first, second)
        self.assertIn(first.approved_at, (instant(14, 31), instant(14, 32)))
        self.assertEqual(self.store.get(self.owner, revision), first)
