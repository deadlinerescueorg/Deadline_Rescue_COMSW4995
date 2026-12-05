"""English and Spanish text the server writes into the ``.ics`` download and feed.

Only the wording lives here: event UIDs are derived from the owner, task and
start time (see ``scheduling.export``), so they never change with language.
The English templates are the original sentences, byte for byte. Both
languages of a key use the same ``{fields}``.
"""

from typing import Final

from .language import Catalog

_EN: Final[dict[str, str]] = {
    # The subscribed calendar's display name.
    "calendar_name": "Deadline Rescue study plan",
    # An event's title when its task has none.
    "event_untitled": "Study session",
    # The reminder; ``{unit}`` is ``unit_one`` or ``unit_other``.
    "alarm_titled": "Study session for {title} starts in {minutes} {unit}",
    "alarm_untitled": "Your study session starts in {minutes} {unit}",
    "unit_one": "minute",
    "unit_other": "minutes",
}

_ES: Final[dict[str, str]] = {
    "calendar_name": "Plan de estudio de Deadline Rescue",
    "event_untitled": "Sesión de estudio",
    "alarm_titled": "Tu sesión de estudio de {title} empieza en {minutes} {unit}",
    "alarm_untitled": "Tu sesión de estudio empieza en {minutes} {unit}",
    "unit_one": "minuto",
    "unit_other": "minutos",
}

CALENDAR: Final = Catalog(_EN, _ES)
