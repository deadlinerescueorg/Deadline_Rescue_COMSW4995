"""English and Spanish templates for the weekly recap (``scheduling.recap_copy``).

The English templates are the original sentences, so English output is
byte-identical. The Spanish ones are written to be warm, calm and never
shaming, not translated word for word. Both languages of a key use the same
``{fields}``. Counted nouns have a ``_one`` and a ``_many`` form because the
two languages pluralise differently.
"""

from typing import Final

from .language import Catalog

_EN: Final[dict[str, str]] = {
    # Counted nouns (``{count}`` is the number).
    "minute_one": "{count} minute",
    "minute_many": "{count} minutes",
    "hour_one": "{count} hour",
    "hour_many": "{count} hours",
    "day_one": "{count} day",
    "day_many": "{count} days",
    "assignment_one": "{count} assignment",
    "assignment_many": "{count} assignments",
    "planned_session_one": "{count} planned session",
    "planned_session_many": "{count} planned sessions",
    "deadline_one": "{count} deadline",
    "deadline_many": "{count} deadlines",
    # A length of time made of hours and minutes.
    "hours_and_minutes": "{hours} {minutes}",
    # Week labels.
    "label_this": "This week",
    "label_last": "Last week",
    "label_other": "That week",
    # The recap itself.
    "quiet_week": "A quiet week. Whenever you're ready, your plan is here.",
    "studied": "{label} you studied {time} across {days}",
    "finished": " and finished {assignments}",
    "progress": ". That's real progress.",
    "kept": "You kept {kept} of your {planned}.",
    "kept_partly": "You kept {kept} of your {planned}, with {partly} partly kept.",
    "deadlines_met_one": "{deadlines} met.",
    "deadlines_met_many": "{deadlines} met.",
    "more": "That's more than last week.",
    "similar": "About the same as last week, which is steady.",
    "slipped_one": "A session slipped — that's normal; your plan already adjusted.",
    "slipped_few": (
        "A couple of sessions slipped — that's normal; your plan already adjusted."
    ),
    "slipped_many": (
        "Some sessions slipped — that's normal; your plan already adjusted."
    ),
    "lighter_day": "Next week looks lighter on {day}.",
}

_ES: Final[dict[str, str]] = {
    "minute_one": "{count} minuto",
    "minute_many": "{count} minutos",
    "hour_one": "{count} hora",
    "hour_many": "{count} horas",
    "day_one": "{count} día",
    "day_many": "{count} días",
    "assignment_one": "{count} tarea",
    "assignment_many": "{count} tareas",
    "planned_session_one": "{count} sesión planeada",
    "planned_session_many": "{count} sesiones planeadas",
    "deadline_one": "{count} fecha de entrega",
    "deadline_many": "{count} fechas de entrega",
    "hours_and_minutes": "{hours} y {minutes}",
    "label_this": "Esta semana",
    "label_last": "La semana pasada",
    "label_other": "Esa semana",
    "quiet_week": "Una semana tranquila. Cuando quieras, tu plan está aquí.",
    "studied": "{label} estudiaste {time} en {days}",
    "finished": " y terminaste {assignments}",
    "progress": ". Eso es un progreso real.",
    "kept": "Cumpliste {kept} de {planned}.",
    "kept_partly": "Cumpliste {kept} de {planned}, y {partly} a medias.",
    "deadlines_met_one": "{deadlines} cumplida.",
    "deadlines_met_many": "{deadlines} cumplidas.",
    "more": "Es más que la semana pasada.",
    "similar": "Más o menos lo mismo que la semana pasada, y eso es constancia.",
    "slipped_one": "Una sesión quedó pendiente, y es normal: tu plan ya se ajustó.",
    "slipped_few": (
        "Un par de sesiones quedaron pendientes, y es normal: tu plan ya se ajustó."
    ),
    "slipped_many": (
        "Algunas sesiones quedaron pendientes, y es normal: tu plan ya se ajustó."
    ),
    "lighter_day": "La próxima semana se ve más ligera el {day}.",
}

RECAP: Final = Catalog(_EN, _ES)
