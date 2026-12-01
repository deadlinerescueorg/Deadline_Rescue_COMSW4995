# Deadline Rescue · Intake and memory

## Setup and demonstration

Follow the [local setup and sample walkthrough](README.md#run-locally) from the repository root. Use Python with SQLite FTS5 enabled for source search. The frontend and API run on the same origin. The sample uses synthetic coursework, the America/New_York time zone and a calendar window starting November 22, 2026. The standalone intake runs offline after dependencies are installed.

## Assignment and calendar parsing

A student can paste instructions or upload a selectable-text PDF. The parser reads each page separately, carries the course heading forward and groups assignment headings with their supporting lines. A course code only sets the course when it opens a line, so room numbers and standards mentioned mid-sentence (“CSB 451”, “ISO 8601”) do not reassign later assignments, and a course heading is never reused as a title. A due cue in the middle of a sentence only starts a candidate when a date or a relative day follows it, so policies such as “late work is due within 48 hours” are not drafted as assignments. Each candidate includes the source filename, page, excerpt, course, title and proposed local deadline. That gives the student a way to resolve “next Friday” without trusting the parser to infer when the instructor wrote it. A missing, ambiguous, conflicting or explicitly zoned deadline is flagged. Clock times are read conservatively: “11:59 p.m.”, “5 PM”, “noon” and clearly 24-hour times (“17:00”, “09:00”, or any time after an ISO date) are accepted, while “at 5:00” could be morning or evening and “midnight” could start or end the day, so both are left blank with a specific note. Zone abbreviations and names, with or without parentheses (“(ET)”, “Eastern Time”, “Pacific”), mark the deadline for conversion. Confirmation requires a valid deadline and an effort estimate. Only confirmed records enter memory.

Deterministic parsing makes the evidence and failure behavior reproducible and avoids sending documents to a model. It assumes readable English text in a logical order. Scans, complex tables and assignments spanning page boundaries can need manual input. The parser enforces PDF, page, text and decoded content-stream limits, and reads PDFs in a child process that is killed after 15 seconds, because a few kilobytes of compressed operators can otherwise take pypdf minutes to interpret. React renders excerpts as text. The timezone conversion at confirmation rejects skipped or repeated local times during daylight-saving transitions.

The calendar reader expands VEVENT recurrence over the requested 14 local days. It applies recurrence exceptions, excludes cancelled and transparent events, clips to the window and merges overlapping intervals within each file. All-day events use local midnight boundaries. Stored half-open UTC intervals can be compared directly with candidate sessions. Reimporting one filename atomically replaces its previous intervals and the import response reports `replaced: true`, so the interface can warn that two different files with the same name overwrite each other. A parse failure preserves them. The student must reimport to expand a later window. Expansion is bounded before and during the work: the importer estimates the rule periods the recurrence library will walk from each DTSTART (a daily rule from year 1 would walk about 740,000 days, while a rule with `COUNT` stops after that many) and rejects files above 200,000, about 1.6 seconds of work, and the expansion itself runs in a child process with a 10-second limit because rules that never match (February 30) are searched to the year 9999. The recurrence query is padded by two days so events whose zones differ from the window's by up to 26 hours (UTC+14 against UTC−12) are not dropped at the edges. A workspace keeps at most 20 calendar files.

## Memory and retrieval

SQLite keeps confirmed task evidence, fixed commitments, completed work entries and immutable schedule versions under a workspace identifier. The schema is versioned with `PRAGMA user_version`; `migrate` applies numbered steps on first use, so opening an existing Week 1 database creates the new tables and later steps can add columns (every INSERT names its columns). Existing tasks start with zero logged minutes. For the team app, bind the owner to the authenticated server-side session. The standalone demo uses an HTTP-only, same-site cookie that is refreshed on every request and expires after 180 days without a visit.

Students can delete what they uploaded. `DELETE /api/intake/tasks/{task_id}` removes one task and its logged work, `DELETE /api/intake/calendars/{source}` removes one calendar's window and busy intervals, and `DELETE /api/intake/workspace` removes every intake record for the workspace and expires the cookie. Each route only touches the caller's workspace and answers 404 for records it cannot see. Scheduling plan versions and agent memory live in other databases owned by those packages. The scheduling and agent apps register their own route at the same path, which clears their stores first and then calls `intake.api.delete_owner_data`, so in the full app the one request deletes everything except the chat-turn rate-limit timestamps, which hold no content and are kept so a signed-in user cannot reset their turn allowance.

A progress update appends an entry with a task ID, timestamp, minute count and retry ID. Within a write transaction, the service checks prior use of that ID and the remaining estimate. A retry of the same update is safe. A conflicting retry or an update exceeding the remaining work returns HTTP 409. The workspace checklist shows estimated, completed and remaining minutes, including finished assignments. For planning, skip tasks with zero remaining minutes.

The agent can call `search_tasks(owner, query, course)` or GET `/api/intake/search?q=...&course=...`. Search indexes only the current workspace's confirmed titles and excerpts, tokenizes the query as literal words, and returns ranked task IDs. A temporary FTS5 index avoids stale search records and fits the small task limit. The scheduler reads remaining effort and busy intervals through `planning_inputs(owner)`.

### Schedule history integration

The combined app at `scheduling.api:app` uses the scheduler's immutable, independently validated version as the history record. The same ID identifies the draft, replan baseline, approval and export. The combined workspace reads scheduling history from `DEADLINE_PLAN_DB` alongside older intake-only snapshots in `DEADLINE_DB`. The intake-only helper `save_validated_plan` and its `intake_plans` table are deprecated and remain only for earlier callers and data. The combined app writes each scheduling version once, preserving its original session titles and times across later edits.

Intake stores the 14-day expansion start and time zone with each calendar import, even when it produces zero intervals. A mismatched planning window requires a fresh import. Calendars from older databases with stored busy intervals and no coverage metadata require one reimport. Older empty imports have no recoverable source record.

## Upload transcript

This trace was recorded against the shipped API using the bundled example files and a fresh SQLite database. “Student” denotes the scripted reviewer. Times shown to students are Eastern.

| Step | Student or application action | Observed result |
| --- | --- | --- |
| 1 | Student uploads `examples/assignments.pdf`. | Page 1 yields “Problem Set 3,” due Nov 29 at 5 PM, and “Project checkpoint,” whose excerpt says “next Friday.” The second deadline is blank. |
| 2 | Application retrieves the workspace before confirmation. | Zero confirmed tasks, busy intervals and plan versions. |
| 3 | Student enters 90 minutes for the problem set, sets the checkpoint to Nov 27 at 5 PM with 60 minutes, and confirms both. | The confirm endpoint reports two confirmed assignments. |
| 4 | Student imports `examples/classes.ics` for the window beginning Nov 22. | Three busy intervals are stored. The excluded Nov 25 class consumes no time. |
| 5 | Student logs 30 minutes on Problem Set 3. | The work endpoint acknowledges 30 minutes. |
| 6 | A fresh client reloads the same workspace. | The checkpoint has 60 minutes remaining and a Nov 27 22:00 UTC deadline. Problem Set 3 has 30 completed, 60 remaining and a Nov 29 22:00 UTC deadline. |

See the [evaluation protocol and results](../evaluation/intake/README.md) for extraction and saved-data accuracy.
