"""English and Spanish details for the agent API's non-chat HTTP errors.

Chat endpoints write their own text with ``agent.messages``. The errors here
come from the other agent routes (the same-site check, attachments, the
key-test limit, the extension-email endpoint) and from proposal handling.
They are raised as ``scheduling.language.LocalizedHTTPException``, so the English
``detail`` is the original message and the app's handler re-renders it in the
request's language. Both languages of a key use the same ``{fields}``.
"""

from typing import Final

from scheduling.language import Catalog

_EN: Final[dict[str, str]] = {
    "cross_site": (
        "This request did not come from the Deadline Rescue page on the same site. "
        "Reload the page and try again."
    ),
    "attach_file": "Attach a .pdf or .ics file.",
    "key_check_busy": (
        "Key testing is busy right now. Please wait {wait} seconds and try again."
    ),
    "key_check_fast": (
        "That's a lot of key tests. Please wait {wait} seconds and try again."
    ),
    "plan_unavailable": "The plan could not be worked out just now. Try again.",
    "not_in_window": "That assignment is not in this planning window.",
    "due_after_window": (
        "That assignment is due after your two-week plan, so it only has a "
        "head start planned. It is not at risk yet, so there is nothing to "
        "ask for."
    ),
    "fits_plan": "That assignment fits in your plan, so there is nothing to ask for.",
    "no_longer_saved": "That assignment is no longer saved.",
    "task_not_found": "Assignment not found.",
    "unknown_proposal": "Unknown proposal type.",
    "replan_failed": "Replanning failed unexpectedly. Try Replan schedule.",
}

_ES: Final[dict[str, str]] = {
    "cross_site": (
        "Esta solicitud no vino de la página de Deadline Rescue en el mismo "
        "sitio. Recarga la página e inténtalo de nuevo."
    ),
    "attach_file": "Adjunta un archivo .pdf o .ics.",
    "key_check_busy": (
        "Ahora mismo hay mucha actividad probando claves. Espera {wait} "
        "segundos e inténtalo de nuevo."
    ),
    "key_check_fast": (
        "Has probado la clave muchas veces seguidas. Espera {wait} segundos e "
        "inténtalo de nuevo."
    ),
    "plan_unavailable": (
        "No pudimos calcular el plan en este momento. Inténtalo de nuevo."
    ),
    "not_in_window": "Esa tarea no está dentro de las dos semanas de este plan.",
    "due_after_window": (
        "Esa tarea vence después de tu plan de dos semanas, así que solo tiene "
        "un adelanto planificado. Aún no está en riesgo, así que no hace falta "
        "pedir nada."
    ),
    "fits_plan": "Esa tarea cabe en tu plan, así que no hace falta pedir nada.",
    "no_longer_saved": "Esa tarea ya no está guardada.",
    "task_not_found": "No encontramos esa tarea en tu espacio.",
    "unknown_proposal": "No reconocemos ese tipo de propuesta.",
    "replan_failed": (
        "No pudimos actualizar el plan. Usa «Replanificar conservando lo que se pueda»."
    ),
}

AGENT_ERRORS: Final = Catalog(_EN, _ES)
