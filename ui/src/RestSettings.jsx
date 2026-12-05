/**
 * "Rest": time the planner always keeps free, so a plan never eats into it.
 *
 * Edits `PUT /api/scheduling/constraints/rest` with
 * `{days_off: ["sunday", ...], meals: [{start, end}], no_study_after,
 * no_study_before, revision}`, where times are local "HH:MM" strings (or
 * null) and `revision` is the shared revision of the workspace limits. The
 * PUT changes only the rest rules; the response is the whole limits record,
 * whose new revision is handed back to the parent so the Study limits form
 * keeps saving against the latest one. A 409 means another tab saved first:
 * the latest rules are loaded and the student is asked to look again.
 *
 * Rest rules are hard: no plan uses them unless the student taps "allow
 * this once" on a plan that doesn't fit. Every control is a native checkbox
 * or time input with a visible label, so it works with a keyboard and a
 * screen reader. When `focusNonce` changes (someone asked to open Rest),
 * the section scrolls into view and its heading takes focus.
 */
import { useEffect, useId, useRef, useState } from "react";
import { json, requestJson } from "./api.js";
import {
  MAX_MEALS,
  MEAL_DEFAULTS,
  REST,
  WEEKDAYS,
  restSummary,
  toRestBody,
  toRestForm,
} from "./rest.js";
import SectionStatus from "./SectionStatus.jsx";
import WhatIfPreview from "./WhatIfPreview.jsx";
import { newId } from "./time.js";

const DEFAULT_AFTER = "22:00";
const DEFAULT_BEFORE = "08:00";

/** Shown after a save lost a race with another tab; the editor is reloaded. */
const CHANGED_ELSEWHERE =
  "Your rest settings changed in another tab — here’s the latest. Check them and save again if you still want to.";

/**
 * @param {object} props
 * @param {object} props.saved The saved rest rules (`rest` of the limits).
 * @param {number|undefined} props.revision Revision of the limits last loaded.
 * @param {boolean} props.disabled Lock the editor (page busy).
 * @param {(section: string, task: () => Promise<string>, focus?: (error: Error|null) => (HTMLElement|null)) => Promise<void>} props.run
 *   Run an action with page locking and per-section feedback.
 * @param {(record: object) => Promise<void>|void} props.onSaved Called with
 *   the saved limits record (new revision) after a save.
 * @param {(record: object) => void} props.onReloaded Called with the latest
 *   limits record after a save lost a race with another tab.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {number} [props.focusNonce] Changes when something asks to open
 *   this section; the heading then takes focus.
 * @param {string} [props.startDate] First planning day, for "what if" previews.
 * @param {string} [props.timeZone] Planning zone, for "what if" previews.
 * @param {() => boolean} [props.onReplan] After a previewed save, asks the page
 *   to replan; returns whether it will (there is a plan to update).
 */
export default function RestSettings({
  saved,
  revision,
  disabled,
  run,
  onSaved,
  onReloaded,
  feedback,
  focusNonce = 0,
  startDate,
  timeZone,
  onReplan,
}) {
  const ids = useId();
  const titleId = `${ids}-title`;
  const heading = useRef(null);
  const [form, setForm] = useState(() => toRestForm(saved));
  const update = (changes) => setForm((f) => ({ ...f, ...changes }));
  const fieldId = (name) => `${ids}-${name}`;

  // The drawer moves focus to its own heading after mount, so wait a frame.
  useEffect(() => {
    if (!focusNonce) return;
    const frame = requestAnimationFrame(() => {
      heading.current?.scrollIntoView?.({ block: "start" });
      heading.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [focusNonce]);

  function toggleDay(day, on) {
    setForm((f) => ({
      ...f,
      daysOff: WEEKDAYS.map(([d]) => d).filter((d) =>
        d === day ? on : f.daysOff.includes(d),
      ),
    }));
  }

  function addMeal() {
    setForm((f) => {
      const taken = new Set(f.meals.map((m) => m.start));
      const [start, end] =
        MEAL_DEFAULTS.find(([s]) => !taken.has(s)) ?? MEAL_DEFAULTS[0];
      return { ...f, meals: [...f.meals, { key: newId(), start, end }] };
    });
  }

  function updateMeal(key, changes) {
    setForm((f) => ({
      ...f,
      meals: f.meals.map((m) => (m.key === key ? { ...m, ...changes } : m)),
    }));
  }

  /** Save the rules; after a previewed save, replan through the usual path. */
  function save({ replan = false } = {}) {
    const body = toRestBody(form, revision);
    return run(
      "rest",
      async () => {
        let record;
        try {
          record = await requestJson(REST, json(body, "PUT"));
        } catch (e) {
          if (e?.status !== 409) throw e;
          // Another tab saved first: show its rules rather than overwrite.
          const latest = await requestJson("/api/scheduling/constraints");
          setForm(toRestForm(latest?.rest));
          onReloaded(latest);
          throw new Error(CHANGED_ELSEWHERE, { cause: e });
        }
        setForm(toRestForm(record?.rest ?? body));
        await onSaved(record);
        if (replan && onReplan?.()) return "Rest saved. Rechecking your plan.";
        return "Rest saved. Your next plan keeps this time free.";
      },
      (error) => {
        if (!error) return heading.current;
        const problem = error?.fields?.[0]?.loc ?? [];
        const meal = problem.indexOf("meals");
        if (meal >= 0 && typeof problem[meal + 1] === "number") {
          const m = form.meals[problem[meal + 1]];
          if (m) return document.getElementById(fieldId(`meal-${m.key}-start`));
        }
        if (problem.includes("no_study_after"))
          return document.getElementById(fieldId("after"));
        if (problem.includes("no_study_before"))
          return document.getElementById(fieldId("before"));
        return heading.current;
      },
    );
  }

  const summary = restSummary(form);
  return (
    <section aria-labelledby={titleId} className="panel rest-settings">
      <h2 id={titleId} ref={heading} tabIndex={-1}>
        Rest
      </h2>
      <p className="hint">
        Time your plans always keep free, so you can rest without falling
        behind. Times are your local time.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <fieldset disabled={disabled}>
          <legend className="visually-hidden">Rest</legend>
          <fieldset className="days-off">
            <legend>Days off</legend>
            <div className="day-toggles">
              {WEEKDAYS.map(([day, short, name]) => (
                <label key={day} className="day-toggle">
                  <input
                    type="checkbox"
                    checked={form.daysOff.includes(day)}
                    // Keep one day for study; the server requires it too.
                    disabled={
                      !form.daysOff.includes(day) &&
                      form.daysOff.length >= WEEKDAYS.length - 1
                    }
                    onChange={(e) => toggleDay(day, e.target.checked)}
                  />
                  <span aria-hidden="true">{short}</span>
                  <span className="visually-hidden">{name}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset className="meals">
            <legend>Meal times</legend>
            {form.meals.length === 0 && (
              <p className="hint">
                None yet. Add lunch or dinner and plans will leave it free.
              </p>
            )}
            {form.meals.map((m, i) => (
              <div key={m.key} className="meal-row">
                <label htmlFor={fieldId(`meal-${m.key}-start`)}>
                  Meal {i + 1}{" "}
                  <span className="visually-hidden">starts at</span>
                </label>
                <input
                  id={fieldId(`meal-${m.key}-start`)}
                  type="time"
                  step={1800}
                  required
                  value={m.start}
                  onChange={(e) => updateMeal(m.key, { start: e.target.value })}
                />
                <span aria-hidden="true">to</span>
                <input
                  id={fieldId(`meal-${m.key}-end`)}
                  aria-label={`Meal ${i + 1} ends at`}
                  type="time"
                  step={1800}
                  required
                  value={m.end}
                  onChange={(e) => updateMeal(m.key, { end: e.target.value })}
                />
                <button
                  type="button"
                  className="link"
                  onClick={() =>
                    update({ meals: form.meals.filter((v) => v.key !== m.key) })
                  }
                >
                  Remove meal {i + 1}
                </button>
              </div>
            ))}
            {form.meals.length < MAX_MEALS && (
              <button type="button" className="secondary" onClick={addMeal}>
                Add a meal time
              </button>
            )}
          </fieldset>
          <fieldset className="study-times">
            <legend>Study times</legend>
            <div className="time-rule">
              <label className="check">
                <input
                  type="checkbox"
                  checked={Boolean(form.after)}
                  onChange={(e) =>
                    update({ after: e.target.checked ? DEFAULT_AFTER : "" })
                  }
                />
                No study after
              </label>
              {form.after && (
                <>
                  <label htmlFor={fieldId("after")} className="visually-hidden">
                    Latest study time
                  </label>
                  <input
                    id={fieldId("after")}
                    type="time"
                    step={1800}
                    required
                    value={form.after}
                    onChange={(e) => update({ after: e.target.value })}
                  />
                </>
              )}
            </div>
            <div className="time-rule">
              <label className="check">
                <input
                  type="checkbox"
                  checked={Boolean(form.before)}
                  onChange={(e) =>
                    update({ before: e.target.checked ? DEFAULT_BEFORE : "" })
                  }
                />
                No study before
              </label>
              {form.before && (
                <>
                  <label
                    htmlFor={fieldId("before")}
                    className="visually-hidden"
                  >
                    Earliest study time
                  </label>
                  <input
                    id={fieldId("before")}
                    type="time"
                    step={1800}
                    required
                    value={form.before}
                    onChange={(e) => update({ before: e.target.value })}
                  />
                </>
              )}
            </div>
          </fieldset>
          <p className="hint">
            {summary ?? "No rest rules yet. Plans can use any free time."}
          </p>
          <div className="row">
            <button>Save rest</button>
          </div>
          <WhatIfPreview
            build={() => ({ rest: toRestBody(form, revision) })}
            resetKey={JSON.stringify(toRestBody(form, revision))}
            startDate={startDate}
            timeZone={timeZone}
            disabled={disabled}
            context="rest"
            onConflict={async () => {
              const latest = await requestJson("/api/scheduling/constraints");
              setForm(toRestForm(latest?.rest));
              onReloaded(latest);
            }}
            onSave={() => save({ replan: true })}
          />
        </fieldset>
      </form>
      <SectionStatus section="rest" feedback={feedback} />
    </section>
  );
}
