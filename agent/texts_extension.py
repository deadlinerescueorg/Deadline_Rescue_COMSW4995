"""English and Spanish wording for the extension email the server builds.

The student picks the email's language in the dialog (it defaults to the UI
language). Everything the server writes around the model's paragraph comes
from here: the subject, greeting, closing and placeholders, the fixed template
fallback and the conflict clause shared by the template and the model prompt.

The English templates are the original sentences, byte for byte. Both
languages of a key use the same ``{fields}``. Durations stay in the terse
``1 h 30 min`` form in both languages, because the fact check
(:func:`agent.extension.check_paragraph`) reads that form.
"""

from typing import Final

from scheduling.catalog import Catalog

_EN: Final[dict[str, str]] = {
    "subject": "Request for an extension: {label}",
    "instructor": "[Instructor name]",
    "student": "[Your name]",
    "greeting": "Dear {instructor},",
    "closing": "Thank you,",
    "default_title": "this assignment",
    "of_course": " for {course}",
    # The five template sentences.
    "intro": "I am writing about {title}{of_course}, which is due {due}. ",
    "conflict_sentence": "I am running into a scheduling conflict: {conflict}. ",
    "reason": (
        "That is the only reason I am asking, and I would rather hand in work I "
        "am proud of than something rushed. "
    ),
    "ask_date": "Would it be possible to extend the deadline to {date}?",
    "ask_little": "Would it be possible to extend the deadline a little?",
    "partial": (
        "If that is not possible, I am glad to submit the part I have finished "
        "by {due} so you can see my progress."
    ),
    # The conflict clause, with the capacity cause when raw capacity is short.
    "conflict_partial": (
        "my schedule only has room for {have} of the {need} I still need"
    ),
    "conflict_none": "my schedule has no room left for the {need} I still need",
    "conflict_capacity": (
        "{gap}: my work due by then adds up to {required} and only "
        "{available} of study time is free"
    ),
    # An extra rule for the model's prompt; empty for English.
    "prompt_language": "",
}

_ES: Final[dict[str, str]] = {
    "subject": "Solicitud de prórroga: {label}",
    "instructor": "[Nombre del profesor]",
    "student": "[Tu nombre]",
    "greeting": "Estimado/a {instructor}:",
    "closing": "Gracias,",
    "default_title": "esta tarea",
    "of_course": " de {course}",
    "intro": "Le escribo por {title}{of_course}, que vence el {due}. ",
    "conflict_sentence": "Tengo un conflicto de horario: {conflict}. ",
    "reason": (
        "Es la única razón por la que lo pido, y prefiero entregar un trabajo "
        "bien hecho antes que algo apresurado. "
    ),
    "ask_date": "¿Sería posible extender la fecha de entrega al {date}?",
    "ask_little": "¿Sería posible darme un poco más de tiempo para entregarlo?",
    "partial": (
        "Si no es posible, con gusto entregaré la parte que ya terminé antes "
        "del {due} para que vea mi avance."
    ),
    "conflict_partial": (
        "mi horario solo tiene espacio para {have} de los {need} que aún necesito"
    ),
    "conflict_none": "mi horario ya no tiene espacio para los {need} que aún necesito",
    "conflict_capacity": (
        "{gap}: mi trabajo con entrega para entonces suma {required} y solo "
        "hay {available} de tiempo de estudio libre"
    ),
    "prompt_language": (
        "- Write the paragraph in Spanish, politely and naturally (address the "
        "instructor as usted).\n"
    ),
}

EXTENSION: Final = Catalog(_EN, _ES)
