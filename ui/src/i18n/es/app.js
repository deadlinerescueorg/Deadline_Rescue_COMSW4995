/** Texto en español de la estructura de la app (App.jsx): pasos, ajustes y avisos. */
export default {
  "app.working": "Trabajando…",
  "app.error.generic": "Algo salió mal. Inténtalo de nuevo.",
  "app.error.restorePlan": "No pudimos recuperar el plan aprobado. {message}",
  "app.retry": "Intentar de nuevo",
  "app.settings": "Ajustes",
  "app.inputsChanged":
    "Tus datos cambiaron, así que dejamos este plan a un lado. Vuelve a planificar para actualizarlo.",
  "app.windowChanged":
    "Las fechas del plan cambiaron. Crea un plan para las fechas nuevas.",

  // El recorrido de tres pasos y sus paneles.
  "app.steps.label": "Pasos",
  "app.steps.add": "Agregar tareas",
  "app.steps.check": "Revisar detalles",
  "app.steps.plan": "Tu plan",
  "app.steps.done": "(listo)",
  "app.intake.legend": "Ingreso de tareas",
  "app.addWork.doneAdding": "Terminé de agregar",
  "app.addWork.noDocument": "¿No tienes un documento?",
  "app.addWork.byHand": "Escríbela a mano",
  "app.check.hint": "Corrige lo que no te cuadre y luego guarda.",
  "app.tabs.label": "Secciones",
  "app.tabs.plan": "Plan",
  "app.tabs.assistant": "Asistente",

  // Resumen de una línea del paso de agregar tareas una vez contraído.
  "app.stepSummary.base": "{title}, {progress}.",
  "app.stepSummary.withCalendars": "{title}, {progress}, {calendars}.",
  "app.stepSummary.saved": {
    one: "{count} tarea guardada",
    other: "{count} tareas guardadas",
  },
  "app.stepSummary.found": {
    one: "{count} encontrada por ahora",
    other: "{count} encontradas por ahora",
  },
  "app.stepSummary.calendars": {
    one: "{count} calendario",
    other: "{count} calendarios",
  },
  "app.addMore": "Agregar más",
  "app.addCalendar": "Agregar un calendario",

  // Nombres que aparecen en "Algo salió mal en {name}".
  "app.boundary.intake": "el ingreso de tareas",
  "app.boundary.schedule": "el horario",
  "app.boundary.assignments": "tus tareas",
  "app.boundary.assistant": "el asistente de planificación",
  "app.boundary.settings": "los ajustes",

  // Envoltorios del panel de ajustes.
  "app.settings.planningDates": "Fechas del plan",
  "app.history.title": "Historial de planes",
  "app.history.latest": "Último plan, creado {time}",
  "app.history.numbered": "Plan {number}, creado {time}",
  "app.history.session": "{title}: de {start} a {end}",
  "app.history.remake": "Crear un borrador nuevo a partir de este plan",
  "app.history.empty": "Aún no hay planes.",
  "app.history.cannotRestore": "No se pudo restaurar este horario.",

  // Resultados de las acciones.
  "app.pace.unchanged": "Esas estimaciones ya habían cambiado.",
  "app.pace.updated": {
    one: "Se actualizó {count} estimación. Estamos revisando tu plan.",
    other: "Se actualizaron {count} estimaciones. Estamos revisando tu plan.",
  },
  "app.extract.reading":
    "Leyendo tu programa del curso… puede tardar uno o dos minutos",
  "app.extract.none":
    "No encontramos tareas ahí. Prueba a pegar la parte con la fecha de entrega o agrega una a mano.",
  "app.extract.nothingNew":
    "No hay nada nuevo: todas las tareas encontradas ya están en tu lista.",
  "app.extract.foundOne": "encontrada. Revisa los detalles abajo",
  "app.extract.foundMany": "encontradas. Revisa los detalles abajo",
  "app.extract.fromAssistant": "del asistente para revisar",
  "app.extract.assistantDuplicate":
    "Las tareas del asistente ya están en tu lista para revisar.",
  "app.confirm.savedNext": {
    one: "{count} tarea guardada. Ahora, crea tu plan.",
    other: "{count} tareas guardadas. Ahora, crea tu plan.",
  },
  "app.confirm.savedReplan": {
    one: "{count} tarea guardada. Estamos revisando tu plan.",
    other: "{count} tareas guardadas. Estamos revisando tu plan.",
  },
  "app.confirm.skippedDocuments": {
    one: "El asistente solo verá fragmentos cortos de un documento: no se guardó su texto completo. Puedes administrar los documentos guardados en Ajustes.",
    other:
      "El asistente solo verá fragmentos cortos de {count} documentos: no se guardó su texto completo. Puedes administrar los documentos guardados en Ajustes.",
  },
  "app.calendar.replaced": {
    one: "Se actualizó {source}: ahora hay {count} horario ocupado guardado.",
    other:
      "Se actualizó {source}: ahora hay {count} horarios ocupados guardados.",
  },
  "app.calendar.added": {
    one: "Se agregó {source}: {count} horario ocupado. Los planes lo tendrán en cuenta.",
    other:
      "Se agregó {source}: {count} horarios ocupados. Los planes los tendrán en cuenta.",
  },
  "app.work.saved": "Avance guardado.",
  "app.finishEarly.done":
    "Terminaste antes, ¡bien! Recordaremos que con estas tareas vas más rápido.",
  "app.priority.saved":
    "Prioridad guardada. Crea el plan de nuevo para usarla.",
  "app.kind.saved": "Guardado. Crea el plan de nuevo para repartir su repaso.",
  "app.stage.added": "Paso agregado.",
  "app.stage.movedAll":
    "Se pasaron {moved} de la estimación de {name}, así que tu total sigue igual.",
  "app.stage.movedSome":
    "Se pasaron {moved} de la estimación de {name}; le quedan {kept} para su paso final.",
  "app.stage.reordered":
    "Pasos reordenados. Crea el plan de nuevo para usarlos.",

  // Eliminar cosas (confirmaciones y resultados).
  "app.remove.task.unavailable": "Este servidor no permite eliminar tareas.",
  "app.remove.calendar.unavailable":
    "Este servidor no permite eliminar calendarios.",
  "app.remove.workspace.unavailable":
    "Este servidor no permite eliminar todos los datos.",
  "app.remove.confirm":
    "¿Eliminar “{title}”? Los minutos que ya registraste seguirán contando para tu límite diario. Esto no se puede deshacer.",
  "app.remove.confirmWithSteps":
    "¿Eliminar “{title}”? Sus pasos se irán con ella. Los minutos que ya registraste seguirán contando para tu límite diario. Esto no se puede deshacer.",
  "app.remove.alreadyRemoved": "“{title}” ya se había eliminado.",
  "app.remove.removed": "Se eliminó “{title}”.",
  "app.clearFinished.confirm": {
    one: "¿Eliminar {count} tarea terminada? Los minutos que ya registraste seguirán contando para tu límite diario. Esto no se puede deshacer.",
    other:
      "¿Eliminar {count} tareas terminadas? Los minutos que ya registraste seguirán contando para tu límite diario. Esto no se puede deshacer.",
  },
  "app.clearFinished.unavailable":
    "Este servidor no permite limpiar las tareas terminadas.",
  "app.clearFinished.done": {
    one: "Se eliminó {count} tarea terminada.",
    other: "Se eliminaron {count} tareas terminadas.",
  },
  "app.removeCalendar.confirm":
    "¿Eliminar los horarios ocupados importados de {source}? Podrás importar el archivo de nuevo más tarde.",
  "app.removeCalendar.alreadyRemoved":
    "Los horarios ocupados de {source} ya se habían eliminado.",
  "app.removeCalendar.removed":
    "Se eliminaron los horarios ocupados de {source}.",
  "app.deleteAll.done": "Se eliminaron todos tus datos. Empiezas de cero.",
};
