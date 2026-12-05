"""English and Spanish details for the intake API's HTTP errors.

Raised as ``scheduling.language.LocalizedHTTPException`` so the English ``detail`` is
the original message and the app's handler re-renders it in the request's
language. Both languages of a key use the same ``{fields}``.

Errors that pass through a lower-level exception's own text (for example a
calendar or time-zone parser's message) are not in this catalog; they stay in
English until those modules carry their own translations.
"""

from typing import Final

from scheduling.language import Catalog

_EN: Final[dict[str, str]] = {
    "stale_task": "This task changed since you looked. Here is the latest version.",
    "stale_stages": "These stages changed since you looked. Here they are now.",
    "too_large": "Request body is too large.",
    "csrf_header": "Send the {header}: {value} header.",
    "sign_in_required": "Sign-in is enabled; serve the app with agent.api:app.",
    "task_not_found": "Assignment not found.",
    "document_not_found": "Document not found.",
    "calendar_not_found": "Calendar not found.",
    "wrong_file_type": "Choose a {suffix} file.",
    "file_too_big": "File exceeds {limit_kib} KiB.",
    "work_entry_used": "Work entry already used for a different update.",
    "work_changed": "Remaining work changed. Refresh before logging progress.",
    "estimate_below_done": "Estimate is below the work already completed.",
    "empty_finish": "Log the time you spent first, then mark it done.",
    "late_stage": (
        "An assignment can't be due before one of its stages. Choose a later date, "
        "or move that stage's deadline earlier first."
    ),
    "local_datetime": "Use a local date and time in the selected time zone.",
    "ambiguous_clock": (
        "Deadline falls in a skipped or repeated clock hour. "
        "Choose an unambiguous time."
    ),
    "deadline_range": "Choose a deadline within the supported date range.",
    "too_many_tasks": (
        "A workspace supports up to {limit} unfinished assignments "
        "that are not yet due. Remove past-due ones or clear finished "
        "ones first."
    ),
    "too_many_stored": (
        "A workspace stores up to {limit} assignments. "
        "Clear finished assignments first."
    ),
    "too_many_calendars": (
        "A workspace supports up to {limit} calendar files. "
        "Delete one before importing another."
    ),
    "stage_of_stage": "A stage can't be split into stages of its own.",
    "too_many_stages": "An assignment can have up to {limit} stages.",
    "stage_after_parent": "A stage can't be due after the assignment itself.",
}

_ES: Final[dict[str, str]] = {
    "stale_task": (
        "Esta tarea cambió desde la última vez que la viste. Aquí tienes la "
        "versión más reciente."
    ),
    "stale_stages": (
        "Estas etapas cambiaron desde la última vez que las viste. Así están ahora."
    ),
    "too_large": "El envío es demasiado grande. Prueba con algo más pequeño.",
    "csrf_header": (
        "Falta el encabezado {header}: {value}. Recarga la página e inténtalo de nuevo."
    ),
    "sign_in_required": (
        "El inicio de sesión está activado; abre la app con agent.api:app."
    ),
    "task_not_found": "No encontramos esa tarea en tu espacio.",
    "document_not_found": "No encontramos ese documento en tu espacio.",
    "calendar_not_found": "No encontramos ese calendario en tu espacio.",
    "wrong_file_type": "Elige un archivo {suffix}.",
    "file_too_big": (
        "El archivo supera los {limit_kib} KiB. Prueba con uno más pequeño."
    ),
    "work_entry_used": (
        "Ese registro de trabajo ya se usó en otra actualización. Recarga e "
        "inténtalo de nuevo."
    ),
    "work_changed": (
        "El trabajo restante cambió. Actualiza la página antes de registrar tu avance."
    ),
    "estimate_below_done": (
        "La estimación es menor que el trabajo que ya completaste. Súbela un "
        "poco para guardar el cambio."
    ),
    "empty_finish": (
        "Primero registra el tiempo que dedicaste y luego márcala como lista."
    ),
    "late_stage": (
        "Una tarea no puede vencer antes que una de sus etapas. Elige una fecha "
        "posterior o adelanta primero la fecha de esa etapa."
    ),
    "local_datetime": (
        "Usa una fecha y una hora locales en la zona horaria que elegiste."
    ),
    "ambiguous_clock": (
        "Esa hora no existe o se repite por el cambio de horario. Elige otra hora."
    ),
    "deadline_range": "Elige una fecha límite dentro del rango de fechas admitido.",
    "too_many_tasks": (
        "Tu espacio admite hasta {limit} tareas sin terminar que aún no vencen. "
        "Quita primero las ya vencidas o limpia las terminadas."
    ),
    "too_many_stored": (
        "Tu espacio guarda hasta {limit} tareas. Limpia primero las terminadas."
    ),
    "too_many_calendars": (
        "Tu espacio admite hasta {limit} archivos de calendario. Elimina uno "
        "antes de importar otro."
    ),
    "stage_of_stage": "Una etapa no se puede dividir en más etapas.",
    "too_many_stages": "Una tarea puede tener hasta {limit} etapas.",
    "stage_after_parent": "Una etapa no puede vencer después de la tarea misma.",
}

INTAKE_ERRORS: Final = Catalog(_EN, _ES)
