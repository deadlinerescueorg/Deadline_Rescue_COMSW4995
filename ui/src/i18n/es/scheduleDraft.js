/** Spanish text for making, approving and exporting a plan (`ScheduleDraft.jsx`). */
export default {
  "scheduleDraft.failedDraft": "No pudimos crear un plan. Inténtalo de nuevo.",
  "scheduleDraft.requestFailed": "La solicitud falló. Inténtalo de nuevo.",
  "scheduleDraft.approvalUnconfirmed":
    "El servidor no confirmó la aprobación de esta versión.",
  "scheduleDraft.studySession": "Sesión de estudio",

  "scheduleDraft.progress.generate": "Creando tu plan…",
  "scheduleDraft.progress.replan": "Actualizando tu plan…",
  "scheduleDraft.progress.approve": "Aprobando tu plan…",
  "scheduleDraft.progress.download": "Preparando el archivo del calendario…",

  "scheduleDraft.outcome.infeasible":
    "Con lo que hay ahora, el trabajo no cabe en estas dos semanas.",
  "scheduleDraft.outcome.unresolved":
    "El plan tardó demasiado en terminar. Inténtalo de nuevo o afloja un límite en Ajustes.",
  "scheduleDraft.outcome.invalid_plan":
    "El plan no pasó la revisión final. Inténtalo de nuevo.",

  "scheduleDraft.approved.plain": "Plan aprobado.",
  "scheduleDraft.approved.covered": {
    one: "Plan aprobado: {duration} en {count} día. Todas las entregas de estas dos semanas están cubiertas.",
    other:
      "Plan aprobado: {duration} en {count} días. Todas las entregas de estas dos semanas están cubiertas.",
  },
  "scheduleDraft.approved.triage": {
    one: "Plan aprobado: {duration} en {count} día. Lo más importante va primero.",
    other:
      "Plan aprobado: {duration} en {count} días. Lo más importante va primero.",
  },
  "scheduleDraft.approved.partial": {
    one: "Plan aprobado: {duration} en {count} día.",
    other: "Plan aprobado: {duration} en {count} días.",
  },

  "scheduleDraft.staleProgress":
    "Se guardó, pero las barras de progreso podrían estar desactualizadas. Recarga la página para actualizarlas.",
  "scheduleDraft.focus.missed": "No pasa nada, a todos nos pasa.",
  "scheduleDraft.focus.nice": "¡Bien hecho!",
  "scheduleDraft.focus.thanks": "Gracias.",
  "scheduleDraft.focus.logged": "Se registraron {duration}.",
  "scheduleDraft.focus.focused": "Te enfocaste durante {duration}.",
  "scheduleDraft.focus.longer":
    "Tardar más de lo planeado es normal; tu ritmo aprende de ello.",
  "scheduleDraft.focus.running": "Tu sesión de {title} sigue en marcha.",
  "scheduleDraft.focus.waiting":
    "Tu sesión de {title} está esperando que registres cómo te fue.",
  "scheduleDraft.focus.return": "Volver a tu sesión",
  "scheduleDraft.focus.fitRest": "Acomodar el resto en mi semana",

  "scheduleDraft.status.restored": "Tu último borrador, esperando aprobación.",
  "scheduleDraft.status.triage":
    "Este es el mejor plan que cabe. Revísalo y luego apruébalo.",
  "scheduleDraft.status.draft": "Borrador listo. Revísalo y luego apruébalo.",
  "scheduleDraft.status.stale":
    "Lo aprobaste antes, pero tus datos han cambiado desde entonces.",
  "scheduleDraft.status.unfit":
    "Este plan aprobado ya no cabe; vuelve a planificar.",
  "scheduleDraft.status.previousApproved":
    "Mostrando el plan aprobado anterior.",
  "scheduleDraft.status.previousDraft": "Mostrando el borrador anterior.",

  "scheduleDraft.approve": "Aprobar este plan",
  "scheduleDraft.download": "Descargar calendario (.ics)",
  "scheduleDraft.replan": "Replanificar conservando lo que se pueda",
  "scheduleDraft.makeNew": "Crear un borrador nuevo",
  "scheduleDraft.startFresh": "Empezar de cero",
  "scheduleDraft.makePlan": "Crear mi plan",

  "scheduleDraft.triage.fallback":
    "Este es el mejor plan que cabe. Algunas tareas tendrán menos tiempo.",
  "scheduleDraft.triage.again": "Volver a crear el mejor plan",
  "scheduleDraft.triage.changeRest": "Cambiar mis reglas de descanso",
  "scheduleDraft.restOnceHint":
    "Este plan usa parte de tu tiempo de descanso, solo esta vez. Tus reglas de descanso seguirán aplicándose a todos los planes siguientes.",
  "scheduleDraft.aboutPlan": "Sobre este plan",
  "scheduleDraft.staleUnfit":
    "Este plan aprobado ya no cabe. Vuelve a planificar para ajustarlo a tus datos.",
  "scheduleDraft.staleChanged":
    "Tus datos cambiaron desde que aprobaste este plan. Vuelve a planificar para ajustarlo.",
  "scheduleDraft.noSessions":
    "No quedan sesiones de estudio en estas dos semanas.",
  "scheduleDraft.excluded": {
    one: "{count} tarea cae fuera de estas dos semanas, así que no está en este plan.",
    other:
      "{count} tareas caen fuera de estas dos semanas, así que no están en este plan.",
  },
};
