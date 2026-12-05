"""Tests for version-specific approval and iCalendar output."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar

from scheduling.export import (
    StoredPlanVersion,
    _alarm,
    export_feed_ics,
    export_plan_ics,
)
from scheduling.models import ScheduleRequest, Session, Task


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC instant for the export fixture."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class IcsExportTests(unittest.TestCase):
    """Export only approved versions that still pass independent validation."""

    def setUp(self) -> None:
        """Create a stored approved version with UTC and local-time records."""
        zone = ZoneInfo("America/New_York")
        historical = Session("lab", instant(13, 30), instant(14))
        self.plan = StoredPlanVersion(
            owner="workspace-a",
            version_id="revision-1",
            request=ScheduleRequest(
                start_date=date(2026, 11, 25),
                timezone=zone.key,
                now=instant(14),
                tasks=(Task("lab", instant(16), 30), Task("essay", instant(16), 30)),
                completed_sessions=(historical,),
            ),
            sessions=(
                Session(
                    "lab",
                    instant(15).astimezone(zone),
                    instant(15, 30).astimezone(zone),
                ),
                Session("essay", instant(14, 30), instant(15)),
            ),
            titles=(("lab", "Lab, résumé; draft\r\nATTACH:example.invalid\x00"),),
            approved_at=instant(14, 1),
        )

    def test_round_trips_utc_times_and_safe_summaries(self) -> None:
        """Keep titles as text while exporting exactly the approved study blocks."""
        data = export_plan_ics(
            self.plan, owner=self.plan.owner, version_id=self.plan.version_id
        )
        cal = Calendar.from_ical(data)
        self.assertEqual(str(cal["VERSION"]), "2.0")
        first, second = cal.walk("VEVENT")
        self.assertEqual(first.decoded("DTSTART"), instant(14, 30))
        self.assertEqual(first.decoded("DTEND"), instant(15))
        self.assertEqual(second.decoded("DTSTART"), instant(15))
        self.assertEqual(second.decoded("DTEND"), instant(15, 30))
        self.assertEqual(second.decoded("DTSTAMP"), instant(14, 1))
        self.assertIn(b"DTSTART:20261125T150000Z\r\n", data)
        self.assertEqual(str(first["SUMMARY"]), "Study session")
        self.assertEqual(
            str(second["SUMMARY"]), "Lab, résumé; draft ATTACH:example.invalid"
        )
        self.assertNotIn("ATTACH", second)
        self.assertNotIn("DESCRIPTION", second)
        self.assertNotIn(b"workspace-a", data)
        self.assertNotIn(b"\x00", data)

    def test_event_ids_are_stable_across_reexports_and_scoped_to_owner(self) -> None:
        """A retained UTC block gets the same calendar UID in another revision."""
        data = export_plan_ics(
            self.plan, owner=self.plan.owner, version_id=self.plan.version_id
        )
        self.assertEqual(
            data,
            export_plan_ics(
                self.plan, owner=self.plan.owner, version_id=self.plan.version_id
            ),
        )
        revised = replace(
            self.plan, version_id="revision-2", approved_at=instant(14, 2)
        )
        different_owner = replace(self.plan, owner="workspace-b")
        expected = [
            str(event["UID"]) for event in Calendar.from_ical(data).walk("VEVENT")
        ]
        for plan in (revised, different_owner):
            exported = export_plan_ics(
                plan, owner=plan.owner, version_id=plan.version_id
            )
            observed = [
                str(event["UID"])
                for event in Calendar.from_ical(exported).walk("VEVENT")
            ]
            if plan.owner == self.plan.owner:
                self.assertEqual(observed, expected)
            else:
                self.assertTrue(set(observed).isdisjoint(expected))
        self.assertEqual(len(set(expected)), 2)

    def test_rejects_draft_version_even_when_the_previous_version_is_approved(
        self,
    ) -> None:
        """Approval belongs to its exact stored version."""
        draft = replace(self.plan, version_id="revision-2", approved_at=None)
        with self.assertRaises(PermissionError):
            export_plan_ics(draft, owner=draft.owner, version_id=draft.version_id)
        with self.assertRaises(PermissionError):
            export_plan_ics(
                self.plan, owner=self.plan.owner, version_id=draft.version_id
            )

    def test_rejects_another_workspace(self) -> None:
        """A matching version is insufficient for cross-workspace export."""
        with self.assertRaises(PermissionError):
            export_plan_ics(
                self.plan, owner="workspace-b", version_id=self.plan.version_id
            )

    def test_revalidates_an_approved_plan_before_export(self) -> None:
        """Approval cannot export an incomplete or altered candidate."""
        invalid = replace(self.plan, sessions=self.plan.sessions[:1])
        with self.assertRaisesRegex(ValueError, "validation"):
            export_plan_ics(invalid, owner=invalid.owner, version_id=invalid.version_id)

    def test_rejects_an_empty_plan(self) -> None:
        """An approved plan with no upcoming work has no events to export."""
        empty = replace(
            self.plan, request=replace(self.plan.request, tasks=()), sessions=()
        )
        with self.assertRaisesRegex(ValueError, "no study sessions"):
            export_plan_ics(empty, owner=empty.owner, version_id=empty.version_id)


class MergedSessionTests(unittest.TestCase):
    """A continuous run of one task is one calendar event."""

    def plan(
        self, *, owner: str = "workspace-a", version: str = "v1"
    ) -> StoredPlanVersion:
        """Four lab blocks, one gap, one more lab block and an essay block."""
        step = timedelta(minutes=30)
        blocks = [
            Session("lab", instant(15) + i * step, instant(15) + (i + 1) * step)
            for i in range(4)
        ]
        blocks.append(Session("lab", instant(18), instant(18, 30)))
        blocks.append(Session("essay", instant(17), instant(17, 30)))
        return StoredPlanVersion(
            owner=owner,
            version_id=version,
            request=ScheduleRequest(
                start_date=date(2026, 11, 25),
                timezone="UTC",
                now=instant(14),
                tasks=(Task("lab", instant(23), 150), Task("essay", instant(23), 30)),
            ),
            sessions=tuple(blocks),
            titles=(("lab", "Lab"), ("essay", "Essay")),
            approved_at=instant(14, 1),
        )

    def events(self, data: bytes) -> list[tuple[str, datetime, datetime, str]]:
        """Return (summary, start, end, uid) for each event."""
        return [
            (str(e["SUMMARY"]), e.decoded("DTSTART"), e.decoded("DTEND"), str(e["UID"]))
            for e in Calendar.from_ical(data).walk("VEVENT")
        ]

    def test_back_to_back_blocks_become_one_event(self) -> None:
        """Four blocks are one two-hour event; the gap keeps another apart."""
        plan = self.plan()
        found = self.events(export_plan_ics(plan, owner="workspace-a", version_id="v1"))
        self.assertEqual(
            [(t, s, e) for t, s, e, _ in found],
            [
                ("Lab", instant(15), instant(17)),
                ("Essay", instant(17), instant(17, 30)),
                ("Lab", instant(18), instant(18, 30)),
            ],
        )

    def test_uids_follow_workspace_task_and_start_not_version(self) -> None:
        """UIDs are stable across versions and differ per workspace."""
        a = self.events(
            export_plan_ics(self.plan(), owner="workspace-a", version_id="v1")
        )
        again = self.events(
            export_plan_ics(
                self.plan(version="v2"), owner="workspace-a", version_id="v2"
            )
        )
        other = self.events(
            export_plan_ics(
                self.plan(owner="workspace-b"), owner="workspace-b", version_id="v1"
            )
        )
        self.assertEqual([x[3] for x in a], [x[3] for x in again])
        self.assertEqual(len({x[3] for x in a}), 3)
        self.assertTrue({x[3] for x in a}.isdisjoint(x[3] for x in other))

    def test_feed_serves_the_same_events_as_the_download(self) -> None:
        """Feed and download share events and UIDs."""
        plan = self.plan()
        download = self.events(
            export_plan_ics(plan, owner="workspace-a", version_id="v1")
        )
        feed = self.events(export_feed_ics(plan, owner="workspace-a"))
        self.assertEqual(download, feed)


class ReminderAlarmTests(unittest.TestCase):
    """Each event carries one calendar-native VALARM, set by the student."""

    LONG = "Análisis de la lección número uno: señalización " * 4

    def plan(self, title: str = "Lab, résumé; draft") -> StoredPlanVersion:
        """An approved one-session plan whose task has ``title``."""
        return StoredPlanVersion(
            owner="workspace-a",
            version_id="v1",
            request=ScheduleRequest(
                start_date=date(2026, 11, 25),
                timezone="UTC",
                now=instant(14),
                tasks=(Task("lab", instant(20), 30),),
            ),
            sessions=(Session("lab", instant(15), instant(15, 30)),),
            titles=(("lab", title),),
            approved_at=instant(14, 1),
        )

    def alarms(self, data: bytes) -> list[Alarm]:
        """Every VALARM nested in the parsed events."""
        return [
            cast("Alarm", sub)
            for event in Calendar.from_ical(data).walk("VEVENT")
            for sub in event.subcomponents
            if sub.name == "VALARM"
        ]

    def export(self, plan: StoredPlanVersion, reminder_minutes: int = 10) -> bytes:
        """Export ``plan`` as a one-off download."""
        return export_plan_ics(
            plan,
            owner="workspace-a",
            version_id="v1",
            reminder_minutes=reminder_minutes,
        )

    def test_default_is_ten_minutes_before_with_a_calm_message(self) -> None:
        """A display alarm triggers ten minutes ahead and names the task."""
        data = self.export(self.plan())
        (alarm,) = self.alarms(data)
        self.assertEqual(str(alarm["ACTION"]), "DISPLAY")
        self.assertEqual(alarm.decoded("TRIGGER"), timedelta(minutes=-10))
        self.assertEqual(
            str(alarm["DESCRIPTION"]),
            "Study session for Lab, résumé; draft starts in 10 minutes",
        )
        self.assertIn(b"TRIGGER:-PT10M\r\n", data)

    def test_trigger_matches_the_setting_in_export_and_feed(self) -> None:
        """Every allowed lead time is written exactly."""
        for minutes in (5, 10, 15, 30):
            with self.subTest(minutes=minutes):
                for data in (
                    self.export(self.plan(), reminder_minutes=minutes),
                    export_feed_ics(
                        self.plan(), owner="workspace-a", reminder_minutes=minutes
                    ),
                ):
                    (alarm,) = self.alarms(data)
                    self.assertEqual(
                        alarm.decoded("TRIGGER"), timedelta(minutes=-minutes)
                    )
                    self.assertTrue(
                        str(alarm["DESCRIPTION"]).endswith(f"in {minutes} minutes")
                    )

    def test_off_writes_no_alarm(self) -> None:
        """Zero minutes means Off: events stay, alarms go."""
        for data in (
            self.export(self.plan(), reminder_minutes=0),
            export_feed_ics(self.plan(), owner="workspace-a", reminder_minutes=0),
        ):
            self.assertEqual(self.alarms(data), [])
            self.assertNotIn(b"VALARM", data)
            self.assertEqual(len(Calendar.from_ical(data).walk("VEVENT")), 1)

    def test_rejects_an_unsupported_lead_time(self) -> None:
        """Only Off, 5, 10, 15 and 30 are valid."""
        with self.assertRaises(ValueError):
            self.export(self.plan(), reminder_minutes=7)

    def test_uids_do_not_change_with_the_setting(self) -> None:
        """Subscribed calendars update events in place instead of duplicating."""
        uids = {
            minutes: [
                str(e["UID"])
                for e in Calendar.from_ical(
                    self.export(self.plan(), reminder_minutes=minutes)
                ).walk("VEVENT")
            ]
            for minutes in (0, 5, 30)
        }
        self.assertEqual(uids[0], uids[5])
        self.assertEqual(uids[5], uids[30])

    def test_untitled_sessions_get_a_generic_message(self) -> None:
        """No title means no name in the alarm, exactly like the summary."""
        (alarm,) = self.alarms(self.export(self.plan(title="  \r\n ")))
        self.assertEqual(
            str(alarm["DESCRIPTION"]), "Your study session starts in 10 minutes"
        )

    def test_alarm_text_never_exceeds_what_the_event_shows(self) -> None:
        """Control characters cannot smuggle properties through the alarm."""
        data = self.export(self.plan("Quiz\r\nATTACH:example.invalid\x00"))
        (alarm,) = self.alarms(data)
        self.assertNotIn("ATTACH", alarm)
        self.assertNotIn(b"\r\nATTACH", data)
        self.assertEqual(
            str(alarm["DESCRIPTION"]),
            "Study session for Quiz ATTACH:example.invalid starts in 10 minutes",
        )

    def test_long_unicode_titles_fold_on_character_boundaries(self) -> None:
        """Lines stay within 75 octets and the folded text parses back whole."""
        data = self.export(self.plan(self.LONG))
        for line in data.split(b"\r\n"):
            self.assertLessEqual(len(line), 75)
        # Unfolding by RFC 5545 (CRLF plus one space) must yield valid UTF-8.
        unfolded = data.replace(b"\r\n ", b"").decode("utf-8")
        self.assertIn("Análisis", unfolded)
        (alarm,) = self.alarms(data)
        title = " ".join(self.LONG.split())
        self.assertEqual(
            str(alarm["DESCRIPTION"]),
            f"Study session for {title} starts in 10 minutes",
        )
        (event,) = Calendar.from_ical(data).walk("VEVENT")
        self.assertEqual(str(event["SUMMARY"]), title)

    def test_calendar_text_is_escaped(self) -> None:
        """Commas and semicolons are backslash-escaped in the raw alarm text."""
        data = self.export(self.plan("A, B; C"))
        unfolded = data.replace(b"\r\n ", b"")
        self.assertIn(b"for A\\, B\\; C starts", unfolded)


class CalendarLanguageTests(unittest.TestCase):
    """The text the server writes into the calendar follows the language."""

    def plan(self, title: str) -> StoredPlanVersion:
        """An approved one-session plan whose task has ``title`` (maybe empty)."""
        return ReminderAlarmTests().plan(title)

    def alarm_text(self, data: bytes) -> str:
        """The description of the one VALARM in ``data``."""
        (alarm,) = [
            sub
            for event in Calendar.from_ical(data).walk("VEVENT")
            for sub in event.subcomponents
            if sub.name == "VALARM"
        ]
        return str(alarm["DESCRIPTION"])

    def test_spanish_text_and_stable_uids(self) -> None:
        """Alarm and fallback title read in Spanish; UIDs never change."""
        plan = self.plan("")
        pairs = (
            (
                export_plan_ics(plan, owner="workspace-a", version_id="v1", lang="en"),
                export_plan_ics(plan, owner="workspace-a", version_id="v1", lang="es"),
            ),
            (
                export_feed_ics(plan, owner="workspace-a", lang="en"),
                export_feed_ics(plan, owner="workspace-a", lang="es"),
            ),
        )
        for english, spanish in pairs:
            (en_event,) = Calendar.from_ical(english).walk("VEVENT")
            (es_event,) = Calendar.from_ical(spanish).walk("VEVENT")
            self.assertEqual(str(en_event["UID"]), str(es_event["UID"]))
            self.assertEqual(str(en_event["SUMMARY"]), "Study session")
            self.assertEqual(str(es_event["SUMMARY"]), "Sesión de estudio")
            self.assertEqual(
                self.alarm_text(spanish), "Tu sesión de estudio empieza en 10 minutos"
            )
            self.assertEqual(
                self.alarm_text(english), "Your study session starts in 10 minutes"
            )

    def test_titled_alarm_and_singular_minute(self) -> None:
        """The task title is kept, and a lead time of 1 is singular."""
        data = export_feed_ics(
            self.plan("Informe"), owner="workspace-a", reminder_minutes=5, lang="es"
        )
        self.assertEqual(
            self.alarm_text(data),
            "Tu sesión de estudio de Informe empieza en 5 minutos",
        )
        self.assertEqual(
            str(_alarm("Informe", 1, "es")["DESCRIPTION"]),
            "Tu sesión de estudio de Informe empieza en 1 minuto",
        )
        self.assertEqual(
            str(_alarm("Lab", 1, "en")["DESCRIPTION"]),
            "Study session for Lab starts in 1 minute",
        )

    def test_feed_name_follows_the_language(self) -> None:
        """The subscribed calendar's name is localized; English is unchanged."""
        plan = self.plan("Lab")
        english = Calendar.from_ical(export_feed_ics(plan, owner="workspace-a"))
        spanish = Calendar.from_ical(
            export_feed_ics(plan, owner="workspace-a", lang="es")
        )
        self.assertEqual(str(english["X-WR-CALNAME"]), "Deadline Rescue study plan")
        self.assertEqual(
            str(spanish["X-WR-CALNAME"]), "Plan de estudio de Deadline Rescue"
        )
