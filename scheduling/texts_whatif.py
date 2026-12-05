"""English and Spanish templates for the what-if summary (``scheduling.whatif``).

The English templates are the original sentences, so English output is
byte-identical. Spanish describes the change in the conditional ("se
agregarían 2 sesiones (jue y vie)"), which is how a person talks about a change
that has not been made. Both languages of a key use the same ``{fields}``.
"""

from typing import Final

from .language import Catalog

_EN: Final[dict[str, str]] = {
    "not_solved": (
        "I couldn't work out in time how this would change your week, so I can't "
        "say. Nothing has been changed."
    ),
    "no_plan_yet": "You don't have an approved plan to compare with yet.",
    "infeasible": (
        "This would not all fit before your deadlines, and there wasn't "
        "time to work out the best plan. Nothing has been changed."
    ),
    "a_study_session": "a study session",
    "an_assignment": "an assignment",
    "sessions_one": "{count} session",
    "sessions_many": "{count} sessions",
    "move": "move {title} from {before} to {after}",
    "move_more_one": "move {count} other session",
    "move_more_many": "move {count} other sessions",
    "add_one": "add {count} session on {days}",
    "add_many": "add {count} sessions on {days}",
    "drop_one": "drop {count} session on {days}",
    "drop_many": "drop {count} sessions on {days}",
    "skipped": "{title} would be skipped",
    "partial": "{title} would get {planned} of its {remaining}",
    "no_baseline": "{no_plan} With this, your plan would have {sessions}.",
    "changes": "This would {clauses}.",
    "no_change": "This would not change your plan.",
    "everything": "Everything",
    "everything_here": "Everything in this plan",
    "would_fit": "{everything} would fit.",
    "on_time": "{everything} is still on time.",
    "give": "Something would have to give: {given}.",
    "left_out_one": (
        "{names} is due before your planning window starts, so it is not in this plan."
    ),
    "left_out_many": (
        "{names} are due before your planning window starts, so they are not in "
        "this plan."
    ),
}

_ES: Final[dict[str, str]] = {
    "not_solved": (
        "No alcancé a calcular a tiempo cómo cambiaría tu semana, así que "
        "prefiero no adivinar. No se cambió nada."
    ),
    "no_plan_yet": "Todavía no tienes un plan aprobado con el cual comparar.",
    "infeasible": (
        "Con este cambio, no todo cabría antes de tus fechas de entrega, y no "
        "hubo tiempo de calcular el mejor plan posible. No se cambió nada."
    ),
    "a_study_session": "una sesión de estudio",
    "an_assignment": "una tarea",
    "sessions_one": "{count} sesión",
    "sessions_many": "{count} sesiones",
    "move": "{title} pasaría del {before} al {after}",
    "move_more_one": "se movería {count} sesión más",
    "move_more_many": "se moverían {count} sesiones más",
    "add_one": "se agregaría {count} sesión ({days})",
    "add_many": "se agregarían {count} sesiones ({days})",
    "drop_one": "se quitaría {count} sesión ({days})",
    "drop_many": "se quitarían {count} sesiones ({days})",
    "skipped": "{title} quedaría fuera",
    "partial": "{title} recibiría {planned} de un total de {remaining}",
    "no_baseline": "{no_plan} Con este cambio, tu plan tendría {sessions}.",
    "changes": "Con este cambio, {clauses}.",
    "no_change": "Este cambio no movería nada de tu plan.",
    "everything": "Todo",
    "everything_here": "Todo lo de este plan",
    "would_fit": "{everything} cabría.",
    "on_time": "{everything} sigue a tiempo.",
    "give": "Algo tendría que quedar fuera: {given}.",
    "left_out_one": (
        "{names} vence antes del primer día de tu plan, así que no está en él."
    ),
    "left_out_many": (
        "{names} vencen antes del primer día de tu plan, así que no están en él."
    ),
}

WHAT_IF: Final = Catalog(_EN, _ES)
