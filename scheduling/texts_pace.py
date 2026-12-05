"""English and Spanish templates for the pace report (``scheduling.pace_report``).

The English templates are the original sentences, so English output is
byte-identical. Both languages of a key use the same ``{fields}``.
"""

from typing import Final

from .language import Catalog

_EN: Final[dict[str, str]] = {
    "stale_suggestion": (
        "This task changed since you looked. Here's the updated suggestion."
    ),
    "report_not_ready": (
        "Once you have finished a few assignments, Deadline Rescue can "
        "offer to fit your plan to how you really work."
    ),
    "report_suggestions": (
        "Based on your finished work, a few estimates could use more room."
    ),
    "report_lined_up": "Your estimates are lining up well with how you work.",
    # One-line suggestion; ``{where}`` is one of the ``where_*`` phrases.
    "suggest_more": (
        "You've tended to need about {percent}% more time than estimated "
        "{where}. Plan with that?"
    ),
    "suggest_less": (
        "You've tended to need about {percent}% less time than estimated "
        "{where}. Plan with that?"
    ),
    "where_course": "on {course} work",
    "where_all": "on your assignments",
}

_ES: Final[dict[str, str]] = {
    "stale_suggestion": (
        "Esta tarea cambió desde la última vez que la viste. Aquí tienes la "
        "sugerencia actualizada."
    ),
    "report_not_ready": (
        "Cuando termines unas cuantas tareas, Deadline Rescue podrá ofrecerte "
        "ajustar tu plan a tu forma real de trabajar."
    ),
    "report_suggestions": (
        "Según lo que ya terminaste, algunas estimaciones podrían tener más margen."
    ),
    "report_lined_up": "Tus estimaciones van muy bien con tu forma de trabajar.",
    "suggest_more": (
        "Sueles necesitar alrededor de un {percent} % más de tiempo del "
        "estimado {where}. ¿Planificamos con eso?"
    ),
    "suggest_less": (
        "Sueles necesitar alrededor de un {percent} % menos de tiempo del "
        "estimado {where}. ¿Planificamos con eso?"
    ),
    "where_course": "en tus tareas de {course}",
    "where_all": "en tus tareas",
}

PACE: Final = Catalog(_EN, _ES)
