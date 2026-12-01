/**
 * "Study limits": the workspace's hard planning constraints.
 *
 * Edits `GET/PUT /api/scheduling/constraints`:
 * `{daily_max_minutes: int|null, blocked: [{start, end, label}]}` where the
 * daily limit is a multiple of 30 minutes (0..1440) and blocked periods are
 * aware ISO datetimes. Servers that also return `study_start`/`study_end`
 * ("HH:MM" or null) get study-hour inputs; otherwise those keys are never
 * sent, because the model forbids unknown fields.
 *
 * Blocked periods are stored as aware ISO strings and shown in the planning
 * time zone, so changing the zone re-displays the same instants instead of
 * silently shifting them. The panel hides itself when the server has no
 * constraints route (404/405).
 */
import { useEffect, useId, useState } from "react";
import { isMissingRoute, json, requestJson } from "./api.js";
import SectionStatus from "./SectionStatus.jsx";
import { isoToZonedLocal, newId, zonedToIso } from "./time.js";

export const CONSTRAINTS = "/api/scheduling/constraints";
const MAX_BLOCKED = 50;
const STEP = 30;
const DAY = 24 * 60;

/** "90" -> "1 h 30 min". */
function minutesLabel(minutes) {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest} min`;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

const DAILY_OPTIONS = Array.from(
  { length: DAY / STEP },
  (_, i) => (i + 1) * STEP,
);

/** Convert the server's constraints into editable form state. */
function toForm(data) {
  const daily = data?.daily_max_minutes;
  return {
    daily: Number.isInteger(daily) ? String(daily) : "",
    blocked: (Array.isArray(data?.blocked) ? data.blocked : []).map((b) => ({
      key: newId(),
      start: typeof b?.start === "string" ? b.start : null,
      end: typeof b?.end === "string" ? b.end : null,
      label: typeof b?.label === "string" ? b.label : "",
    })),
    studyHours: Boolean(data && ("study_start" in data || "study_end" in data)),
    studyStart: data?.study_start ?? "",
    studyEnd: data?.study_end ?? "",
  };
}

/** Build the PUT body from form state. */
function toBody(form) {
  const body = {
    daily_max_minutes: form.daily === "" ? null : Number(form.daily),
    blocked: form.blocked.map(({ start, end, label }) => ({
      start,
      end,
      label: label.trim(),
    })),
  };
  if (form.studyHours) {
    body.study_start = form.studyStart || null;
    body.study_end = form.studyEnd || null;
  }
  return body;
}

/**
 * @param {object} props
 * @param {string} props.timeZone Planning zone for blocked-period inputs.
 * @param {boolean} props.disabled Lock the editor (page busy).
 * @param {(section: string, task: () => Promise<string>, focus?: (error: Error|null) => (HTMLElement|null)) => Promise<void>} props.run
 *   Run an action with page locking and per-section feedback.
 * @param {() => Promise<void>} props.onSaved Called after a successful save.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 */
export default function StudyLimits({
  timeZone,
  disabled,
  run,
  onSaved,
  feedback,
}) {
  const titleId = useId();
  const dailyId = useId();
  const [state, setState] = useState("loading");
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [form, setForm] = useState(() => toForm(null));

  useEffect(() => {
    let active = true;
    requestJson(CONSTRAINTS).then(
      (data) => {
        if (!active) return;
        setForm(toForm(data));
        setState("ready");
      },
      (e) => {
        if (!active) return;
        if (isMissingRoute(e)) return setState("missing");
        setLoadError(e.message);
        setState("failed");
      },
    );
    return () => {
      active = false;
    };
  }, [attempt]);

  if (state === "missing") return null;

  const update = (changes) => setForm((f) => ({ ...f, ...changes }));
  const updateBlocked = (key, changes) =>
    setForm((f) => ({
      ...f,
      blocked: f.blocked.map((b) => (b.key === key ? { ...b, ...changes } : b)),
    }));
  const fieldId = (b, field) => `limits-${b.key}-${field}`;

  function save() {
    const body = toBody(form);
    return run(
      "limits",
      async () => {
        const saved = await requestJson(CONSTRAINTS, json(body, "PUT"));
        setForm(toForm(saved ?? body));
        await onSaved();
        return (
          "Study limits saved. Replan the schedule and approve it again so " +
          "the plan follows the new limits."
        );
      },
      (error) => {
        const problem = error?.fields?.[0]?.loc ?? [];
        const index = problem.indexOf("blocked");
        if (index >= 0 && typeof problem[index + 1] === "number") {
          const b = form.blocked[problem[index + 1]];
          const field = problem[index + 2] === "end" ? "end" : "start";
          if (b) return document.getElementById(fieldId(b, field));
        }
        if (problem.includes("daily_max_minutes"))
          return document.getElementById(dailyId);
        return document.getElementById(titleId);
      },
    );
  }

  const dailyOptions =
    form.daily !== "" && !DAILY_OPTIONS.includes(Number(form.daily))
      ? [Number(form.daily), ...DAILY_OPTIONS]
      : DAILY_OPTIONS;
  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId} tabIndex={-1}>
        Study limits
      </h2>
      <p>
        Limits apply to every new draft and replan. Times are in {timeZone}.
      </p>
      {state === "loading" && <p>Loading your limits…</p>}
      {state === "failed" && (
        <p className="error" role="alert">
          Could not load your study limits. {loadError}{" "}
          <button
            type="button"
            className="link"
            onClick={() => {
              setState("loading");
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </button>
        </p>
      )}
      {state === "ready" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <fieldset disabled={disabled}>
            <legend className="visually-hidden">Study limits</legend>
            <label htmlFor={dailyId}>Most study time per day</label>
            <select
              id={dailyId}
              value={form.daily}
              onChange={(e) => update({ daily: e.target.value })}
            >
              <option value="">No limit</option>
              {dailyOptions.map((m) => (
                <option key={m} value={String(m)}>
                  {minutesLabel(m)}
                </option>
              ))}
            </select>
            {form.studyHours && (
              <div className="fields">
                <label>
                  Study hours start
                  <input
                    type="time"
                    step={1800}
                    value={form.studyStart}
                    onChange={(e) => update({ studyStart: e.target.value })}
                  />
                </label>
                <label>
                  Study hours end
                  <input
                    type="time"
                    step={1800}
                    value={form.studyEnd}
                    onChange={(e) => update({ studyEnd: e.target.value })}
                  />
                </label>
              </div>
            )}
            <h3>Blocked periods</h3>
            {form.blocked.length === 0 && <p>No blocked periods.</p>}
            {form.blocked.map((b, i) => (
              <fieldset key={b.key} className="blocked">
                <legend>Blocked period {i + 1}</legend>
                <div className="fields">
                  <label>
                    Starts
                    <input
                      id={fieldId(b, "start")}
                      type="datetime-local"
                      required
                      value={b.start ? isoToZonedLocal(b.start, timeZone) : ""}
                      onChange={(e) =>
                        updateBlocked(b.key, {
                          start: zonedToIso(e.target.value, timeZone),
                        })
                      }
                    />
                  </label>
                  <label>
                    Ends
                    <input
                      id={fieldId(b, "end")}
                      type="datetime-local"
                      required
                      value={b.end ? isoToZonedLocal(b.end, timeZone) : ""}
                      onChange={(e) =>
                        updateBlocked(b.key, {
                          end: zonedToIso(e.target.value, timeZone),
                        })
                      }
                    />
                  </label>
                  <label>
                    Label (optional)
                    <input
                      maxLength={200}
                      value={b.label}
                      onChange={(e) =>
                        updateBlocked(b.key, { label: e.target.value })
                      }
                    />
                  </label>
                </div>
                <button
                  type="button"
                  className="link"
                  onClick={() =>
                    setForm((f) => ({
                      ...f,
                      blocked: f.blocked.filter((v) => v.key !== b.key),
                    }))
                  }
                >
                  Remove blocked period {i + 1}
                </button>
              </fieldset>
            ))}
            <div className="row">
              <button
                type="button"
                className="secondary"
                disabled={form.blocked.length >= MAX_BLOCKED}
                onClick={() =>
                  update({
                    blocked: [
                      ...form.blocked,
                      { key: newId(), start: null, end: null, label: "" },
                    ],
                  })
                }
              >
                Add blocked period
              </button>
              <button>Save limits</button>
            </div>
          </fieldset>
        </form>
      )}
      <SectionStatus section="limits" feedback={feedback} />
    </section>
  );
}
