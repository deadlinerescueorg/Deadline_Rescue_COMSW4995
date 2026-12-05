"""English and Spanish templates for plan explanations (``scheduling.explain``).

Covers the solver status lines, the infeasible and triage explanations, head
starts, exam spacing, rest, stage order, waiting steps and replan change
lines. The English templates are the original sentences, so English output is
byte-identical; the Spanish ones are written to read naturally and calmly,
not word for word. Both languages of a key use the same ``{fields}``.
"""

from typing import Final

from .language import Catalog

_EN: Final[dict[str, str]] = {
    # Solver outcomes (``STATUS_TEXT``).
    "status_feasible": "A complete schedule passed independent validation.",
    "status_optimal": (
        "A complete schedule passed independent validation and keeps as many "
        "earlier study blocks as possible."
    ),
    "status_triage": (
        "This plan leaves some confirmed work unplanned. It passed independent "
        "validation and plans as much as the solver found room for, most "
        "important first; the work it leaves out is listed."
    ),
    "status_infeasible": "The solver proved that the confirmed work cannot fit.",
    "status_unresolved": (
        "The solver ran out of time before finding a schedule. This does not "
        "prove that the work cannot fit; nothing was changed."
    ),
    "status_solver_error": "The solver failed unexpectedly; nothing was changed.",
    "status_invalid_plan": (
        "The solver's schedule failed independent validation, so it was "
        "discarded and nothing was changed."
    ),
    # Fallback names when a title is unknown.
    "an_assignment": "an assignment",
    "the_exam": "the exam",
    "study_block": "Study block",
    # Durations.
    "hours_one": "{count} hour",
    "hours_many": "{count} hours",
    "minutes_one": "{count} minute",
    "minutes_many": "{count} minutes",
    "hours_minutes": "{hours} {minutes}",
    # Infeasible plans.
    "rules_rest": "ordering, daily limits, rest time and busy times",
    "rules_plain": "ordering, daily limits and busy times",
    "infeasible_combined": (
        "Every deadline has enough free time on its own, but the tasks cannot "
        "all fit together once {rules} are combined. "
        "Freeing time or moving a deadline would help."
    ),
    "infeasible_rest_fits": (
        "Work due by {due} ({names}) needs {required}, but only {available} of "
        "study time is free before then once your rest is kept ({rest}). Using "
        "about {missing} of rest time before then would cover it. You can let "
        "this plan use rest time just this once, or change your rest rules in "
        "Settings."
    ),
    "infeasible_short": (
        "Work due by {due} ({names}) needs {required}, but only {available} of "
        "study time remain before then. About {missing} more would need to be "
        "freed, or a deadline, estimate or daily limit changed."
    ),
    "infeasible_rest_gain": (
        " Your rest rules ({rest}) also keep {gain} free before then."
    ),
    # Triage plans.
    "everything_fits": "Everything fits.",
    "triage_lead_important": "Everything important fits.",
    "triage_lead_high": "Everything marked high priority fits.",
    "triage_lead_some": (
        "Not everything is in this plan, so the most important work comes first."
    ),
    "triage_skipped": "{name} is skipped",
    "triage_partial": "{name} gets {planned} of its {remaining}",
    "triage_rest_kept": " once your rest is kept ({rest})",
    "triage_capacity": (
        "the work due by {due} needs {required}, but only {available} of study "
        "time is free before then{kept}."
    ),
    "triage_rules_rest": "busy times, rest time",
    "triage_rules_plain": "busy times",
    "triage_combined": (
        "no single deadline is over capacity, but the deadlines, daily "
        "limit, {rules} and task order together limit this plan."
    ),
    "triage_close_rest": (
        "You can change an assignment's priority and make the plan again, or "
        "let this plan use some rest time just this once."
    ),
    "triage_close": "You can change an assignment's priority and make the plan again.",
    "triage": "{lead} {details}. Here's why: {reason} {closing}",
    # Head starts on work due after the window.
    "head_start_rule": (
        "since head starts come after work due sooner and keep days to six hours."
    ),
    "head_start_none": (
        "No head start on {name}, due {due}, yet: no free daytime is left, {rule}"
    ),
    "head_start_lead": (
        "A head start on {name}, due {due}: {planned} of its {remaining} in these "
        "two weeks"
    ),
    "head_start_short": (
        "{lead}. A fair share is {target}, but the rest doesn't fit in the free "
        "daytime left, {rule}"
    ),
    "head_start_full": "{lead}, its fair share of the time until then.",
    # Exam review spacing.
    "spacing_spread": (
        "{name} review is spread over {days}, a little each day, which helps it stick."
    ),
    "spacing_one_day": (
        "Only one day was free before {name}, so its review is on that day."
    ),
    "spacing_few_days": (
        "Only {free} days were free before {name}, so review is split across those."
    ),
    "spacing_room": (
        "{name} review is on {days}, the days with room left around your other "
        "work and limits."
    ),
    # Rest rules.
    "rest_days_off": "{days} off",
    "rest_day_plural": "{day}s",
    "rest_meals_one": "{windows} kept free for meals",
    "rest_meals_many": "{windows} kept free for meals",
    "rest_no_before": "no study before {time}",
    "rest_no_after": "no study after {time}",
    "reason_day_off": "{day} is your day off",
    "reason_meal": "{window} is kept free for meals",
    "that_time": "that time",
    "reason_after": "you don't study after {time}",
    "reason_before": "you don't study before {time}",
    "reason_rest": "that time is rest time",
    "place_day_off": "{day}, your day off",
    "place_meal": "{window} for meals",
    "place_after": "after {time}",
    "place_before": "before {time}",
    "place_rest": "rest time",
    "rest_protected": "Your rest is protected: {summary}.",
    "rest_unused": "This plan didn't need any of your rest time after all.",
    "rest_used": (
        "Just this once, this plan uses {duration} of your rest time ({places}). "
        "Your rest rules apply again to your next plan."
    ),
    # Replan changes.
    "move_busy": "its old time now overlaps busy or blocked time",
    "move_outside": "its old time is now outside your study hours",
    "move_other": "other changes needed that time",
    "move_span": "from {old} to {new}",
    "moved_rest": "{title}: {reason}, so this moved {span}.",
    "moved": "{title}: moved {span} because {reason}.",
    "added": "{title}: added {when}.",
    "removed": "{title}: removed {when}; it is no longer needed or no longer fits.",
    # Stage order and waiting steps.
    "order_chain": (
        "In order: {chain}. Each starts once the one before is planned to finish."
    ),
    "order_then": ", then ",
    "order_after_one": "{name} starts once {joined} is planned to finish.",
    "order_after_many": "{name} starts once {joined} are planned to finish.",
    "waiting": (
        "Up next, once the steps before them are done: {joined}. They aren't "
        "planned yet; make the plan again as you finish each step."
    ),
}

_ES: Final[dict[str, str]] = {
    "status_feasible": "Tu horario está completo y pasó una revisión independiente.",
    "status_optimal": (
        "Tu horario está completo, pasó una revisión independiente y conserva "
        "todas las sesiones tempranas de estudio que fue posible."
    ),
    "status_triage": (
        "Este plan deja sin programar parte del trabajo confirmado. Pasó una "
        "revisión independiente e incluye todo lo que cupo, empezando por lo "
        "más importante; abajo ves lo que quedó fuera."
    ),
    "status_infeasible": (
        "El planificador comprobó que el trabajo confirmado no cabe en el "
        "tiempo disponible."
    ),
    "status_unresolved": (
        "Al planificador se le acabó el tiempo antes de encontrar un horario. "
        "Eso no quiere decir que el trabajo no quepa; no se cambió nada."
    ),
    "status_solver_error": (
        "El planificador falló de forma inesperada; no se cambió nada."
    ),
    "status_invalid_plan": (
        "El horario del planificador no pasó la revisión independiente, así "
        "que se descartó y no se cambió nada."
    ),
    "an_assignment": "una tarea",
    "the_exam": "el examen",
    "study_block": "Sesión de estudio",
    "hours_one": "{count} hora",
    "hours_many": "{count} horas",
    "minutes_one": "{count} minuto",
    "minutes_many": "{count} minutos",
    "hours_minutes": "{hours} y {minutes}",
    "rules_rest": (
        "el orden, los límites diarios, el descanso y los horarios ocupados"
    ),
    "rules_plain": "el orden, los límites diarios y los horarios ocupados",
    "infeasible_combined": (
        "Cada fecha de entrega tiene suficiente tiempo libre por sí sola, pero "
        "las tareas no caben todas juntas al combinar {rules}. Liberar algo de "
        "tiempo o mover una fecha de entrega ayudaría."
    ),
    "infeasible_rest_fits": (
        "El trabajo que vence el {due} ({names}) necesita {required}, pero, "
        "respetando tu descanso ({rest}), solo hay {available} libres para "
        "estudiar antes de ese momento. Usar cerca de {missing} de tu tiempo de "
        "descanso antes de esa fecha alcanzaría. Puedes dejar que este plan use "
        "tiempo de descanso solo por esta vez, o cambiar tus reglas de descanso "
        "en Ajustes."
    ),
    "infeasible_short": (
        "El trabajo que vence el {due} ({names}) necesita {required}, pero solo "
        "quedan {available} libres para estudiar antes de ese momento. Habría "
        "que liberar cerca de {missing} más, o cambiar una fecha de entrega, una "
        "estimación o el límite diario."
    ),
    "infeasible_rest_gain": (
        " Además, tus reglas de descanso ({rest}) reservan {gain} antes de ese momento."
    ),
    "everything_fits": "Todo cabe.",
    "triage_lead_important": "Todo lo importante cabe.",
    "triage_lead_high": "Todo lo que marcaste como prioridad alta cabe.",
    "triage_lead_some": (
        "No todo entra en este plan, así que lo más importante va primero."
    ),
    "triage_skipped": "{name} queda fuera",
    "triage_partial": "{name} recibe {planned} de un total de {remaining}",
    "triage_rest_kept": ", respetando tu descanso ({rest})",
    "triage_capacity": (
        "el trabajo que vence el {due} necesita {required}, pero solo hay "
        "{available} libres para estudiar antes de ese momento{kept}."
    ),
    "triage_rules_rest": "los horarios ocupados, el descanso",
    "triage_rules_plain": "los horarios ocupados",
    "triage_combined": (
        "ninguna fecha de entrega se pasa del tiempo disponible por sí sola, "
        "pero las fechas, el límite diario, {rules} y el orden de las tareas, "
        "juntos, limitan este plan."
    ),
    "triage_close_rest": (
        "Puedes cambiar la prioridad de una tarea y volver a armar el plan, o "
        "dejar que este plan use algo de tiempo de descanso solo por esta vez."
    ),
    "triage_close": (
        "Puedes cambiar la prioridad de una tarea y volver a armar el plan."
    ),
    "triage": "{lead} {details}. Te cuento por qué: {reason} {closing}",
    "head_start_rule": (
        "porque los adelantos van después del trabajo que vence antes y ningún "
        "día pasa de seis horas."
    ),
    "head_start_none": (
        "Todavía no hay adelanto para {name}, que vence el {due}: no queda "
        "tiempo libre de día, {rule}"
    ),
    "head_start_lead": (
        "Un adelanto para {name}, que vence el {due}: {planned} de un total de "
        "{remaining} en estas dos semanas"
    ),
    "head_start_short": (
        "{lead}. Lo justo serían {target}, pero el resto no cabe en el tiempo "
        "libre de día que queda, {rule}"
    ),
    "head_start_full": "{lead}, su parte justa del tiempo hasta entonces.",
    "spacing_spread": (
        "El repaso de {name} se reparte entre {days}, un poco cada día, lo que "
        "te ayuda a recordarlo mejor."
    ),
    "spacing_one_day": (
        "Solo había un día libre antes de {name}, así que el repaso queda ese día."
    ),
    "spacing_few_days": (
        "Solo había {free} días libres antes de {name}, así que el repaso se "
        "reparte entre ellos."
    ),
    "spacing_room": (
        "El repaso de {name} queda en estos días: {days}, los que tienen espacio "
        "entre tu otro trabajo y tus límites."
    ),
    "rest_days_off": "{days} libres",
    "rest_day_plural": "{day}",
    "rest_meals_one": "{windows} reservado para comer",
    "rest_meals_many": "{windows} reservados para comer",
    "rest_no_before": "sin estudiar antes de {time}",
    "rest_no_after": "sin estudiar después de {time}",
    "reason_day_off": "el {day} es tu día libre",
    "reason_meal": "{window} está reservado para comer",
    "that_time": "ese horario",
    "reason_after": "no estudias después de {time}",
    "reason_before": "no estudias antes de {time}",
    "reason_rest": "ese horario es de descanso",
    "place_day_off": "el {day}, tu día libre",
    "place_meal": "{window}, para comer",
    "place_after": "después de {time}",
    "place_before": "antes de {time}",
    "place_rest": "tiempo de descanso",
    "rest_protected": "Tu descanso está protegido: {summary}.",
    "rest_unused": "Al final, este plan no necesitó nada de tu tiempo de descanso.",
    "rest_used": (
        "Solo por esta vez, este plan usa {duration} de tu tiempo de descanso "
        "({places}). Tus reglas de descanso vuelven a aplicarse en tu próximo "
        "plan."
    ),
    "move_busy": "su horario anterior ahora choca con un horario ocupado o bloqueado",
    "move_outside": "su horario anterior ahora queda fuera de tus horas de estudio",
    "move_other": "otros cambios necesitaban ese tiempo",
    "move_span": "del {old} al {new}",
    "moved_rest": "{title}: {reason}, así que se movió {span}.",
    "moved": "{title}: se movió {span} porque {reason}.",
    "added": "{title}: se agregó el {when}.",
    "removed": "{title}: se quitó el {when}; ya no hace falta o ya no cabe.",
    "order_chain": (
        "En orden: {chain}. Cada paso empieza cuando está previsto que termine "
        "el anterior."
    ),
    "order_then": ", luego ",
    "order_after_one": "{name} empieza cuando está previsto que termine {joined}.",
    "order_after_many": "{name} empieza cuando está previsto que terminen {joined}.",
    "waiting": (
        "Lo que sigue, cuando termines los pasos anteriores: {joined}. Todavía "
        "no están en el plan; vuelve a armarlo a medida que termines cada paso."
    ),
}

EXPLAIN: Final = Catalog(_EN, _ES)
