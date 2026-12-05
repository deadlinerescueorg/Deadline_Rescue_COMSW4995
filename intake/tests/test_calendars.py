"""Calendar expansion edge cases: hostile recurrences, zone edges and overrides.

The hostile cases must fail fast with a student-safe message instead of
pinning a CPU; the remaining cases pin recurrence semantics that the happy-path
tests do not reach (DST, RECURRENCE-ID and extreme UTC offsets).
"""

import time
import unittest
from datetime import date
from unittest.mock import patch

from intake import calendars
from intake.calendars import CalendarError, busy_intervals

NY = "America/New_York"
START = date(2026, 11, 22)


def ics(*events: str) -> bytes:
    """Wrap VEVENT bodies in a minimal VCALENDAR document."""
    body = "".join(f"BEGIN:VEVENT\n{e.strip()}\nEND:VEVENT\n" for e in events)
    return f"BEGIN:VCALENDAR\nVERSION:2.0\n{body}END:VCALENDAR\n".encode()


def spans(data: bytes, start: date = START, tz: str = NY) -> list[tuple[str, str]]:
    """Return busy intervals as ``(start, end)`` pairs.

    The bounded child-process result must equal an in-process expansion, which
    is also what coverage measures (child processes are not traced).
    """
    rows = busy_intervals(data, start, tz)
    if rows != calendars.expand((data, start, tz)):
        raise AssertionError("bounded and in-process expansion differ")
    return [(r["start"], r["end"]) for r in rows]


class HostileRecurrenceTests(unittest.TestCase):
    """Recurrences that would take minutes to expand are rejected quickly."""

    def assert_fast_rejection(self, data: bytes, message: str) -> None:
        """Assert that importing ``data`` fails with ``message`` within 3 s."""
        began = time.perf_counter()
        with self.assertRaisesRegex(CalendarError, message):
            busy_intervals(data, START, NY)
        self.assertLess(time.perf_counter() - began, 3)

    def test_daily_rule_from_year_one_is_rejected(self) -> None:
        """A daily rule starting in year 1 would walk ~740,000 days."""
        data = ics("UID:a\nDTSTART:00010101T150000Z\nDURATION:PT1H\nRRULE:FREQ=DAILY")
        self.assert_fast_rejection(data, "started many years ago")

    def test_many_old_weekly_rules_are_rejected(self) -> None:
        """The expansion budget is shared by every event in the file."""
        events = [
            f"UID:{n}\nDTSTART:17000101T150000Z\nDURATION:PT1H\nRRULE:FREQ=WEEKLY"
            for n in range(20)
        ]
        self.assert_fast_rejection(ics(*events), "started many years ago")

    def test_many_open_ended_daily_rules_since_2016_import(self) -> None:
        """Thirty daily stand-ups that began in 2016 are an ordinary calendar."""
        events = [
            f"UID:{n}\nDTSTART:20160104T150000Z\nDURATION:PT15M\nRRULE:FREQ=DAILY"
            for n in range(30)
        ]
        self.assertEqual(len(spans(ics(*events))), 14)

    def test_count_limited_rules_cost_only_their_count(self) -> None:
        """Ten-occurrence rules from 1990 end long before the window."""
        events = [
            f"UID:{n}\nDTSTART:19900101T150000Z\nDURATION:PT1H\n"
            "RRULE:FREQ=DAILY;COUNT=10"
            for n in range(20)
        ]
        self.assertEqual(spans(ics(*events)), [])

    def test_never_matching_rule_hits_the_time_limit(self) -> None:
        """February 30 never occurs, so the library would search to year 9999."""
        data = ics(
            "UID:a\nDTSTART:20261101T150000Z\nDURATION:PT1H\n"
            "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30"
        )
        with patch.object(calendars, "TIME_LIMIT_SECONDS", 1):
            self.assert_fast_rejection(data, "took too long")

    def test_old_yearly_and_bounded_rules_still_import(self) -> None:
        """A birthday since 1950 and a long-finished daily rule are cheap."""
        data = ics(
            "UID:a\nDTSTART;VALUE=DATE:19501125\nRRULE:FREQ=YEARLY",
            "UID:b\nDTSTART:19000101T150000Z\nDURATION:PT1H\n"
            "RRULE:FREQ=DAILY;UNTIL=19000201T000000Z",
        )
        self.assertEqual(
            spans(data),
            [("2026-11-25T05:00:00+00:00", "2026-11-26T05:00:00+00:00")],
        )

    def test_cost_estimate(self) -> None:
        """Steps count rule periods from DTSTART to the earlier of UNTIL/window."""
        self.assertEqual(
            calendars.recurrence_steps("DAILY", 1, date(2026, 1, 1), date(2026, 1, 11)),
            11,
        )
        self.assertEqual(
            calendars.recurrence_steps("WEEKLY", 2, date(2026, 1, 1), date(2026, 3, 1)),
            5,
        )
        self.assertEqual(
            calendars.recurrence_steps("YEARLY", 1, date(2027, 1, 1), date(2026, 1, 1)),
            0,
        )
        # COUNT stops the walk early, whatever the window.
        self.assertEqual(
            calendars.recurrence_steps(
                "DAILY", 1, date(1990, 1, 1), date(2026, 1, 1), count=10
            ),
            10,
        )
        self.assertEqual(
            calendars.recurrence_steps(
                "DAILY", 1, date(2026, 1, 1), date(2026, 1, 11), count=50
            ),
            11,
        )


class InProcessValidationTests(unittest.TestCase):
    """Rejections raised inside the child, exercised in-process for coverage."""

    def test_rejections_match_the_bounded_path(self) -> None:
        """Each rejection carries the same message in and out of the sandbox."""
        cases = {
            "subdaily": ics(
                "UID:a\nDTSTART:20261123T150000Z\nDURATION:PT1H\nRRULE:FREQ=HOURLY"
            ),
            "missing uid": ics("DTSTART:20261123T150000Z\nDURATION:PT1H"),
            "unknown tzid": ics(
                "UID:a\nDTSTART;TZID=Nowhere/Fake:20261123T150000\nDURATION:PT1H"
            ),
            "not a calendar": b"BEGIN:VEVENT\nUID:a\nEND:VEVENT\n",
            "garbage": b"\x00\x01 not ical",
            "too long": ics(
                "UID:a\nDTSTART:00010101T150000Z\nDURATION:PT1H\nRRULE:FREQ=DAILY"
            ),
            "too many events": ics(
                *(f"UID:{n}\nDTSTART:20261123T150000Z" for n in range(1501))
            ),
        }
        for name, data in cases.items():
            with self.subTest(name):
                with self.assertRaises(CalendarError) as bounded:
                    busy_intervals(data, START, NY)
                with self.assertRaises(CalendarError) as local:
                    calendars.expand((data, START, NY))
                self.assertEqual(str(bounded.exception), str(local.exception))

    def test_cancelled_transparent_and_duration_events(self) -> None:
        """Cancelled/transparent events are free; DURATION sets the end."""
        data = ics(
            "UID:a\nDTSTART:20261123T150000Z\nDURATION:PT90M",
            "UID:b\nDTSTART:20261124T150000Z\nDURATION:PT1H\nSTATUS:CANCELLED",
            "UID:c\nDTSTART:20261125T150000Z\nDURATION:PT1H\nTRANSP:TRANSPARENT",
        )
        self.assertEqual(
            spans(data), [("2026-11-23T15:00:00+00:00", "2026-11-23T16:30:00+00:00")]
        )


class AvailabilityTests(unittest.TestCase):
    """Declined invitations and events shown as free do not block study time."""

    BASE = "UID:{u}\nDTSTART:2026112{d}T150000Z\nDURATION:PT1H\n"

    def busy(self, extra: str) -> bool:
        """Return whether one event with the ``extra`` lines is busy."""
        data = ics(self.BASE.format(u="a", d=3) + extra)
        return bool(spans(data))

    def test_declined_invitation_is_free(self) -> None:
        """An invite the student declined (the only guest) is not busy."""
        self.assertFalse(self.busy("ATTENDEE;PARTSTAT=DECLINED:mailto:me@school.edu"))

    def test_organised_event_stays_busy_when_the_student_is_unknown(self) -> None:
        """Without an address for the student, guests declining proves nothing.

        Outlook and Apple name the calendar with a display name, so a declining
        guest could be the student (invited) or a friend (the student
        organised it). The event stays busy either way.
        """
        organised = (
            "ORGANIZER:mailto:me@school.edu\n"
            "ATTENDEE;PARTSTAT=DECLINED:mailto:a@school.edu"
        )
        invited = (
            "ORGANIZER:mailto:prof@school.edu\n"
            "ATTENDEE;PARTSTAT=ACCEPTED:mailto:prof@school.edu\n"
            "ATTENDEE;PARTSTAT=DECLINED:mailto:me@school.edu"
        )
        for lines in (organised, invited):
            for name in (b"", b"X-WR-CALNAME:My Calendar\n"):
                with self.subTest(lines=lines, name=name):
                    data = ics(self.BASE.format(u="a", d=3) + lines).replace(
                        b"VERSION:2.0\n", b"VERSION:2.0\n" + name
                    )
                    self.assertTrue(spans(data))

    def test_organizer_declining_its_own_event_frees_it(self) -> None:
        """The organizer's own DECLINED reply still counts."""
        self.assertFalse(
            self.busy(
                "ORGANIZER:mailto:prof@school.edu\n"
                "ATTENDEE;PARTSTAT=DECLINED:mailto:prof@school.edu\n"
                "ATTENDEE;PARTSTAT=DECLINED:mailto:me@school.edu"
            )
        )

    def test_other_responses_stay_busy(self) -> None:
        """Accepted, tentative, needs-action and mixed replies still block."""
        for lines in (
            "ATTENDEE;PARTSTAT=ACCEPTED:mailto:me@school.edu",
            "ATTENDEE;PARTSTAT=TENTATIVE:mailto:me@school.edu",
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:me@school.edu",
            "ATTENDEE;PARTSTAT=DECLINED:mailto:a@school.edu\n"
            "ATTENDEE;PARTSTAT=ACCEPTED:mailto:b@school.edu",
            "ATTENDEE:mailto:me@school.edu",
        ):
            with self.subTest(lines=lines):
                self.assertTrue(self.busy(lines))

    def test_microsoft_free_status_is_free(self) -> None:
        """``X-MICROSOFT-CDO-BUSYSTATUS:FREE`` is treated like TRANSP."""
        self.assertFalse(self.busy("X-MICROSOFT-CDO-BUSYSTATUS:FREE"))
        self.assertFalse(self.busy("X-MICROSOFT-CDO-BUSYSTATUS:free"))

    def test_other_microsoft_statuses_stay_busy(self) -> None:
        """BUSY, TENTATIVE and OOF block time."""
        for status in ("BUSY", "TENTATIVE", "OOF"):
            with self.subTest(status=status):
                self.assertTrue(self.busy(f"X-MICROSOFT-CDO-BUSYSTATUS:{status}"))

    def test_event_the_student_organised_stays_busy_when_guests_decline(self) -> None:
        """The calendar owner's own status decides, not the guests' replies."""
        event = (
            "UID:a\nDTSTART:20261123T150000Z\nDURATION:PT1H\n"
            "ORGANIZER:mailto:me@school.edu\n"
            "ATTENDEE;PARTSTAT=DECLINED:mailto:a@school.edu\n"
            "ATTENDEE;PARTSTAT=DECLINED:mailto:b@school.edu"
        )
        data = ics(event).replace(
            b"VERSION:2.0\n", b"VERSION:2.0\nX-WR-CALNAME:me@school.edu\n"
        )
        self.assertTrue(spans(data))
        # The same file from a guest's calendar is a declined invitation.
        guest = data.replace(b"me@school.edu\nBEGIN", b"a@school.edu\nBEGIN")
        self.assertEqual(spans(guest), [])

    def test_declined_recurring_series_is_free(self) -> None:
        """A declined weekly invitation is skipped for every occurrence."""
        data = ics(
            "UID:a\nDTSTART:20261123T150000Z\nDURATION:PT1H\nRRULE:FREQ=DAILY;COUNT=3\n"
            "ATTENDEE;PARTSTAT=DECLINED:mailto:me@school.edu"
        )
        self.assertEqual(spans(data), [])


class SemanticsTests(unittest.TestCase):
    """Recurrence semantics across DST, overrides and extreme offsets."""

    def test_weekly_recurrence_across_dst(self) -> None:
        """A 10:00 New York class keeps its wall-clock time after DST ends."""
        data = ics(
            "UID:a\nDTSTART;TZID=America/New_York:20261027T100000\n"
            "DTEND;TZID=America/New_York:20261027T110000\nRRULE:FREQ=WEEKLY;COUNT=2"
        )
        self.assertEqual(
            spans(data, date(2026, 10, 25)),
            [
                ("2026-10-27T14:00:00+00:00", "2026-10-27T15:00:00+00:00"),
                ("2026-11-03T15:00:00+00:00", "2026-11-03T16:00:00+00:00"),
            ],
        )

    def test_recurrence_id_override_moves_one_instance(self) -> None:
        """A RECURRENCE-ID override replaces exactly one occurrence."""
        data = ics(
            "UID:s\nDTSTART:20261124T150000Z\nDTEND:20261124T160000Z\n"
            "RRULE:FREQ=WEEKLY;COUNT=2",
            "UID:s\nRECURRENCE-ID:20261201T150000Z\n"
            "DTSTART:20261202T180000Z\nDTEND:20261202T190000Z",
        )
        self.assertEqual(
            spans(data),
            [
                ("2026-11-24T15:00:00+00:00", "2026-11-24T16:00:00+00:00"),
                ("2026-12-02T18:00:00+00:00", "2026-12-02T19:00:00+00:00"),
            ],
        )

    def test_extreme_offsets_at_window_edges(self) -> None:
        """Events 26 hours apart in local time still land inside the window."""
        late = ics(
            "UID:k\nDTSTART;TZID=Pacific/Kiritimati:20261207T010000\n"
            "DTEND;TZID=Pacific/Kiritimati:20261207T020000"
        )
        self.assertEqual(
            spans(late, tz="Etc/GMT+12"),
            [("2026-12-06T11:00:00+00:00", "2026-12-06T12:00:00+00:00")],
        )
        early = ics(
            "UID:w\nDTSTART;TZID=Etc/GMT+12:20261120T230000\n"
            "DTEND;TZID=Etc/GMT+12:20261121T000000"
        )
        self.assertEqual(
            spans(early, tz="Pacific/Kiritimati"),
            [("2026-11-21T11:00:00+00:00", "2026-11-21T12:00:00+00:00")],
        )


if __name__ == "__main__":
    unittest.main()
