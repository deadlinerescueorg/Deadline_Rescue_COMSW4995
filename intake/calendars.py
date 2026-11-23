"""Expand VEVENTs in the selected local 14-day window and merge busy intervals."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from icalendar import Calendar
import recurring_ical_events


def zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            "Choose a valid IANA time zone, such as America/New_York."
        ) from exc


def instant(value, tz):
    if not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz)
    return value.astimezone(timezone.utc)


def busy_intervals(data, start: date, tz_name):
    tz = zone(tz_name)
    lo, hi = (instant(d, tz) for d in (start, start + timedelta(days=14)))
    try:
        cal = Calendar.from_ical(data)
        if cal.name != "VCALENDAR":
            raise ValueError("Expected a VCALENDAR file.")
        events = cal.walk("VEVENT")
        if len(events) > 1500:
            raise ValueError("Please import a smaller calendar.")
        for event in events:
            if event.errors or "DTSTART" not in event or "UID" not in event:
                raise ValueError("A calendar event is missing valid dates or its UID.")
            for key in ("DTSTART", "DTEND", "RECURRENCE-ID"):
                prop = event.get(key)
                if (
                    prop
                    and prop.params.get("TZID")
                    and getattr(prop.dt, "tzinfo", None) is None
                ):
                    raise ValueError("Unknown calendar time zone.")
            for rule in (event.get("RRULE"), event.get("EXRULE")):
                if rule and (
                    str(rule["FREQ"][0]) in {"SECONDLY", "MINUTELY", "HOURLY"}
                    or any(k in rule for k in ("BYSECOND", "BYMINUTE", "BYHOUR"))
                ):
                    raise ValueError(
                        "Subdaily recurrence is outside the supported calendar scope."
                    )
        spans = []
        # Date bounds cover floating and all-day events near UTC date boundaries.
        for item in recurring_ical_events.of(cal).between(
            start - timedelta(days=1), start + timedelta(days=15)
        ):
            if (
                str(item.get("STATUS", "")).upper() == "CANCELLED"
                or str(item.get("TRANSP", "")).upper() == "TRANSPARENT"
            ):
                continue
            begin = item.decoded("DTSTART")
            finish = (
                item.decoded("DTEND")
                if "DTEND" in item
                else begin + item.decoded("DURATION")
            )
            a, b = max(lo, instant(begin, tz)), min(hi, instant(finish, tz))
            if b > a:
                spans.append((a, b))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            "Invalid or unsupported calendar. Check the file and retry."
        ) from exc
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [dict(start=a.isoformat(), end=b.isoformat()) for a, b in merged]
