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


class StoreCase(unittest.TestCase):
    """Provide a temporary scheduling database and an eligible two-task plan."""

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


class PlanStoreTests(StoreCase):
    """Check immutable snapshots and workspace-bound approval transactions."""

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


class ApprovalOrderTests(StoreCase):
    """Approval sequence, rollback, migration, corrupt rows and draft limits."""

    def test_latest_approval_follows_approval_order_not_timestamps(self) -> None:
        """A later approval wins even if the clock reported an earlier time."""
        first, second = self.draft(), self.draft()
        self.store.approve(self.owner, first.version_id, instant(14, 40))
        later = self.store.approve(self.owner, second.version_id, instant(14, 35))
        self.assertEqual(self.store.latest_approved(self.owner), later)

    def test_reapproving_an_older_version_rolls_back(self) -> None:
        """Approving an earlier approved version again makes it the latest."""
        first, second = self.draft(), self.draft()
        original = self.store.approve(self.owner, first.version_id, instant(14, 31))
        self.store.approve(self.owner, second.version_id, instant(14, 32))
        again = self.store.approve(self.owner, first.version_id, instant(14, 33))
        self.assertEqual(again, original)
        self.assertEqual(self.store.latest_approved(self.owner), original)

    def test_migrates_a_database_without_the_sequence_column(self) -> None:
        """Existing approvals keep their timestamp order after the upgrade."""
        old, newer = self.draft(), self.draft()
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("DROP TABLE plan_versions")
            database.execute(
                "CREATE TABLE plan_versions (owner TEXT NOT NULL, version_id TEXT"
                " NOT NULL, snapshot BLOB NOT NULL, approved_at TEXT,"
                " PRIMARY KEY (owner, version_id))"
            )
            database.execute("PRAGMA user_version = 0")
        for plan, stamp in ((newer, instant(14, 50)), (old, instant(14, 40))):
            self.store_legacy(plan, stamp)
        self.assertEqual(self.latest_id(), newer.version_id)
        third = self.draft()
        self.store.approve(self.owner, third.version_id, instant(14, 1))
        self.assertEqual(self.latest_id(), third.version_id)
        with closing(sqlite3.connect(self.path)) as database:
            self.assertEqual(database.execute("PRAGMA user_version").fetchone()[0], 5)

    def test_upgrades_a_version_one_database_with_checkins(self) -> None:
        """A database from before check-ins gains the table and keeps its plans."""
        plan = self.draft()
        self.store.approve(self.owner, plan.version_id, instant(14, 40))
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("DROP TABLE IF EXISTS session_checkins")
            database.execute("PRAGMA user_version = 1")
        self.assertEqual(self.latest_id(), plan.version_id)
        self.assertEqual(self.store.checkins(self.owner, plan.version_id), [])
        with closing(sqlite3.connect(self.path)) as database:
            self.assertEqual(database.execute("PRAGMA user_version").fetchone()[0], 5)

    def test_upgrades_check_ins_recorded_before_the_focus_timer(self) -> None:
        """Version 4 check-ins gain an empty ``actual_minutes`` and still read."""
        plan = self.draft()
        self.store.approve(self.owner, plan.version_id, instant(14, 40))
        block = plan.sessions[0]
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("DROP TABLE session_checkins")
            database.execute(
                "CREATE TABLE session_checkins (owner TEXT NOT NULL, version_id TEXT"
                " NOT NULL, session_id TEXT NOT NULL, task_id TEXT NOT NULL,"
                " start TEXT NOT NULL, end TEXT NOT NULL, outcome TEXT NOT NULL,"
                " logged_minutes INTEGER NOT NULL, recorded TEXT NOT NULL,"
                " PRIMARY KEY (owner, version_id, session_id))"
            )
            database.execute(
                "INSERT INTO session_checkins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.owner,
                    plan.version_id,
                    "s",
                    block.task_id,
                    block.start.isoformat(),
                    block.end.isoformat(),
                    "done",
                    30,
                    block.end.isoformat(),
                ),
            )
            database.execute("PRAGMA user_version = 4")
        (stored,) = self.store.checkins(self.owner, plan.version_id)
        self.assertEqual((stored.logged_minutes, stored.actual_minutes), (30, None))
        with closing(sqlite3.connect(self.path)) as database:
            self.assertEqual(database.execute("PRAGMA user_version").fetchone()[0], 5)

    def store_legacy(self, plan: StoredPlanVersion, stamp: datetime) -> None:
        """Write a row in the pre-migration layout (no approval sequence)."""
        fresh = PlanStore(Path(self.path.parent / "fresh.sqlite3"))
        copy = fresh.create_draft(
            self.owner, plan.request, plan.sessions, titles=dict(plan.titles)
        )
        with closing(sqlite3.connect(fresh.path)) as source:
            snapshot = source.execute(
                "SELECT snapshot FROM plan_versions WHERE version_id = ?",
                (copy.version_id,),
            ).fetchone()[0]
        snapshot = snapshot.replace(copy.version_id.encode(), plan.version_id.encode())
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute(
                "INSERT INTO plan_versions VALUES (?, ?, ?, ?)",
                (self.owner, plan.version_id, snapshot, stamp.isoformat()),
            )

    def latest_id(self) -> str | None:
        """Return the latest approved version ID through a fresh store."""
        latest = PlanStore(self.path).latest_approved(self.owner)
        return None if latest is None else latest.version_id

    def test_corrupt_snapshots_are_skipped_and_logged(self) -> None:
        """A damaged row does not break history or the latest approval."""
        good = self.draft()
        self.store.approve(self.owner, good.version_id, instant(14, 31))
        broken = self.draft()
        self.store.approve(self.owner, broken.version_id, instant(14, 32))
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute(
                "UPDATE plan_versions SET snapshot = ? WHERE version_id = ?",
                (b"{not json", broken.version_id),
            )
        with self.assertLogs("scheduling.plan_store", "WARNING") as logs:
            history = self.store.history(self.owner)
            latest = self.store.latest_approved(self.owner)
        self.assertEqual([plan.version_id for plan in history], [good.version_id])
        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual(latest.version_id, good.version_id)
        self.assertIn(broken.version_id, " ".join(logs.output))

    def test_keeps_only_the_latest_unapproved_drafts(self) -> None:
        """Old unapproved drafts are pruned; approved versions never are."""
        approved = self.draft()
        self.store.approve(self.owner, approved.version_id, instant(14, 31))
        with patch("scheduling.plan_store.MAX_UNAPPROVED_DRAFTS", 3):
            drafts = [self.draft() for _ in range(5)]
            self.store.create_draft(
                "workspace-b", self.request, self.sessions, titles={}
            )
        kept = [plan.version_id for plan in self.store.history(self.owner)]
        self.assertEqual(
            kept,
            [plan.version_id for plan in reversed(drafts[-3:])] + [approved.version_id],
        )
        self.assertEqual(len(self.store.history("workspace-b")), 1)
