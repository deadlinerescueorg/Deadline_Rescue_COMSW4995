/**
 * "Today": the approved plan's sessions still ahead today, each with a
 * "Start session" button that opens the focus view.
 *
 * A session can be started from 15 minutes before its planned start (the
 * server accepts its check-in from then); until then the row says when.
 * Only one focus timer runs at a time. While one runs, its own row offers
 * "Return to your session" and the other rows wait, with one line saying
 * why. Sessions that already ended are not listed here; they wait in "How
 * did it go?", which has its own "Start session" for a session done late.
 */
import { useId } from "react";
import { canStartAt, EARLY_START_MS, matchesSession } from "./focusTimer.js";
import { useI18n } from "./i18n/index.js";
import {
  checkInKey,
  clock,
  clockRange,
  shortTitle,
  todayBlocks,
} from "./plan.js";

/**
 * @param {object} props
 * @param {string} props.version Approved plan version.
 * @param {object[]} props.sessions The plan's sessions.
 * @param {object[]} props.checkIns Check-ins recorded for this version.
 * @param {Map<string, string>} props.titles Assignment titles by id.
 * @param {string} props.timeZone IANA zone of the plan.
 * @param {Date} props.now
 * @param {object|null} props.timer The focus timer, if one exists.
 * @param {(block: object) => void} props.onStart Start timing a session.
 * @param {() => void} props.onReturn Reopen the running session.
 */
export default function TodaySessions({
  version,
  sessions,
  checkIns,
  titles,
  timeZone,
  now,
  timer,
  onStart,
  onReturn,
}) {
  const { t } = useI18n();
  const headingId = useId();
  const blocks = todayBlocks(sessions, checkIns, timeZone, now);
  if (!blocks.length) return null;
  const elsewhere =
    timer && !blocks.some((block) => matchesSession(timer, version, block));
  return (
    <section className="today" aria-labelledby={headingId}>
      <h3 id={headingId}>{t("todaySessions.title")}</h3>
      {elsewhere && <p className="hint">{t("todaySessions.oneAtATime")}</p>}
      <ul className="today__list">
        {blocks.map((block) => {
          const title = shortTitle(
            titles.get(block.task_id) ?? t("todaySessions.studySession"),
          );
          const mine = matchesSession(timer, version, block);
          return (
            <li
              key={checkInKey(block.task_id, block.start)}
              className="today__item"
            >
              <div className="today__what">
                <strong>{title}</strong>
                <span>{clockRange(block.start, block.end, timeZone)}</span>
              </div>
              {mine ? (
                <button type="button" onClick={onReturn}>
                  {t("todaySessions.return")}
                </button>
              ) : !canStartAt(block, now.getTime()) ? (
                // The check-in would be refused before then (server rule).
                <span className="hint">
                  {t("todaySessions.startFrom", {
                    time: clock(
                      new Date(Date.parse(block.start) - EARLY_START_MS),
                      timeZone,
                    ),
                  })}
                </span>
              ) : (
                <button
                  type="button"
                  className="secondary"
                  disabled={Boolean(timer)}
                  onClick={() => onStart(block)}
                >
                  {t("todaySessions.start")}
                  <span className="visually-hidden">, {title}</span>
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
