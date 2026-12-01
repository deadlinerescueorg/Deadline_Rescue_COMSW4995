/** A two-week view of the work blocks in a validated schedule. */
import { useId, useState } from "react";
import "./WeeklySchedule.css";

const DAYS_PER_WEEK = 7;
const DAY_LABEL = { weekday: "short", month: "short", day: "numeric" };
const dayHeading = new Intl.DateTimeFormat("en-US", {
  ...DAY_LABEL,
  timeZone: "UTC",
});
const weekHeading = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});

function weekDays(startDate, week) {
  return Array.from({ length: DAYS_PER_WEEK }, (_, index) => {
    // UTC arithmetic advances a calendar date through months and clock changes.
    const date = new Date(`${startDate}T00:00:00Z`);
    date.setUTCDate(date.getUTCDate() + week * DAYS_PER_WEEK + index);
    return { date, key: date.toISOString().slice(0, 10), sessions: [] };
  });
}

function localDate(formatter, instant) {
  const fields = Object.fromEntries(
    formatter.formatToParts(instant).map(({ type, value }) => [type, value]),
  );
  return `${fields.year}-${fields.month}-${fields.day}`;
}

function sessionKey(session) {
  return `${session.task_id}@${Date.parse(session.start)}`;
}

/** Cached formatters for one zone; building Intl formatters is not cheap. */
const zoneFormats = new Map();

function formatsFor(timeZone) {
  let formats = zoneFormats.get(timeZone);
  if (!formats) {
    formats = {
      dateParts: new Intl.DateTimeFormat("en-US", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        timeZone,
      }),
      day: new Intl.DateTimeFormat("en-US", { ...DAY_LABEL, timeZone }),
      clock: new Intl.DateTimeFormat("en-US", {
        hourCycle: "h23",
        hour: "2-digit",
        minute: "2-digit",
        timeZoneName: "short",
        timeZone,
      }),
    };
    zoneFormats.set(timeZone, formats);
  }
  return formats;
}

/**
 * Render a plan from its local start date and UTC session timestamps.
 *
 * When supplied, `changes` describes the difference from the previous
 * version: `moved` pairs previous and current records (shown on the moved
 * block), `added` blocks are marked new, and `removed` blocks are listed
 * under the calendar because they no longer appear in it.
 */
export default function WeeklySchedule({
  startDate,
  timeZone,
  tasks,
  sessions,
  changes,
}) {
  const [week, setWeek] = useState(0);
  const titleId = useId();
  const days = weekDays(startDate, week);
  const byDay = new Map(days.map((day) => [day.key, day.sessions]));
  const formats = formatsFor(timeZone);
  for (const session of sessions ?? []) {
    const key = localDate(formats.dateParts, new Date(session.start));
    byDay.get(key)?.push(session);
  }
  const byTask = new Map((tasks ?? []).map((task) => [task.id, task]));
  const movedFrom = new Map(
    (changes?.moved ?? []).map((move) => [
      sessionKey(move.current),
      move.previous,
    ]),
  );
  const added = new Set((changes?.added ?? []).map(sessionKey));

  return (
    <section aria-labelledby={titleId} className="weekly-schedule">
      <div className="row">
        <h3 id={titleId}>Weekly schedule</h3>
        <div className="row">
          <button
            type="button"
            className="secondary"
            disabled={week === 0}
            onClick={() => setWeek(0)}
          >
            Previous week
          </button>
          <button
            type="button"
            className="secondary"
            disabled={week === 1}
            onClick={() => setWeek(1)}
          >
            Next week
          </button>
        </div>
      </div>
      <p className="weekly-schedule__range">
        {weekHeading.formatRange(days[0].date, days.at(-1).date)} · {timeZone}
      </p>
      <div
        className="weekly-schedule__scroll"
        role="region"
        aria-label="Week calendar"
        tabIndex={0}
      >
        <ol className="weekly-schedule__days">
          {days.map((day) => (
            <li key={day.key} className="weekly-schedule__day">
              <h4>
                <time dateTime={day.key}>{dayHeading.format(day.date)}</time>
              </h4>
              {day.sessions.length > 0 && (
                <ol className="weekly-schedule__blocks">
                  {day.sessions
                    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start))
                    .map((session) => {
                      const key = sessionKey(session);
                      return (
                        <StudyBlock
                          key={key}
                          session={session}
                          task={byTask.get(session.task_id)}
                          previous={movedFrom.get(key)}
                          isNew={added.has(key)}
                          formats={formats}
                        />
                      );
                    })}
                </ol>
              )}
            </li>
          ))}
        </ol>
      </div>
      {days.every((day) => day.sessions.length === 0) && (
        <p role="status">No study sessions this week.</p>
      )}
      <ChangeList changes={changes} byTask={byTask} formats={formats} />
    </section>
  );
}

/**
 * List the blocks a replan added and removed, in words.
 *
 * Removed blocks are no longer in the calendar, so this is the only place the
 * student can see what was taken out. Moved blocks are shown on the block.
 */
function ChangeList({ changes, byTask, formats }) {
  const rows = [
    ...(changes?.removed ?? []).map((session) => ["Removed", session]),
    ...(changes?.added ?? []).map((session) => ["Added", session]),
  ];
  if (!rows.length) return null;
  const when = (session) =>
    `${formats.day.format(new Date(session.start))}, ` +
    `${formats.clock.format(new Date(session.start))}`;
  return (
    <div className="weekly-schedule__changes">
      <h4>Changes from the previous version</h4>
      <ul>
        {rows.map(([kind, session]) => (
          <li key={`${kind}:${sessionKey(session)}`}>
            <strong>{kind}:</strong>{" "}
            {byTask.get(session.task_id)?.title ?? "Study session"} ·{" "}
            <time dateTime={session.start}>{when(session)}</time>
          </li>
        ))}
      </ul>
    </div>
  );
}

function StudyBlock({ session, task, previous, isNew, formats }) {
  const start = new Date(session.start);
  const end = new Date(session.end);
  const crossesMidnight =
    localDate(formats.dateParts, start) !== localDate(formats.dateParts, end);
  let className = "weekly-schedule__block";
  if (previous) className += " weekly-schedule__block--moved";
  else if (isNew) className += " weekly-schedule__block--added";

  return (
    <li className={className}>
      {isNew && <p className="weekly-schedule__change">New</p>}
      <p className="weekly-schedule__time">
        <time dateTime={session.start}>{formats.clock.format(start)}</time>
        {" – "}
        <time dateTime={session.end}>
          {crossesMidnight && `${formats.day.format(end)}, `}
          {formats.clock.format(end)}
        </time>
      </p>
      <strong>{task?.title ?? "Study session"}</strong>
      {task?.course && <small>{task.course}</small>}
      {previous && (
        <p className="weekly-schedule__change">
          Moved from{" "}
          <time dateTime={previous.start}>
            {formats.day.format(new Date(previous.start))},{" "}
            {formats.clock.format(new Date(previous.start))}
          </time>
        </p>
      )}
    </li>
  );
}
