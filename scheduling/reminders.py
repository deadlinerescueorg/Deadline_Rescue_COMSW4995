"""The student's calendar-reminder preference.

Each study session in the ``.ics`` download and the subscription feed can carry
a ``VALARM`` so the student's own calendar app reminds them shortly before it
starts. The preference is how many minutes ahead, or off. It is a workspace
preference, not a planning input: it is not part of the input fingerprint, so
changing it never makes an approved plan stale.
"""

from typing import Final

# Minutes before a session; 0 means Off. The default is a gentle 10.
REMINDER_CHOICES: Final[tuple[int, ...]] = (0, 5, 10, 15, 30)
DEFAULT_REMINDER_MINUTES: Final = 10


def check_reminder_minutes(minutes: int) -> int:
    """Return ``minutes`` when it is an offered choice.

    Raises:
        ValueError: The value is not Off (0), 5, 10, 15 or 30.
    """
    if minutes not in REMINDER_CHOICES:
        raise ValueError(f"Reminder must be one of {list(REMINDER_CHOICES)} minutes.")
    return minutes
