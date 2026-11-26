# Deadline Rescue · Intake and memory

## Setup and demonstration

Follow the [local setup and sample walkthrough](README.md#run-locally) from the repository root. Use Python with SQLite FTS5 enabled for source search. The frontend and API run on the same origin. The sample uses synthetic coursework, the America/New_York time zone and a calendar window starting November 22, 2026. The standalone intake runs offline after dependencies are installed.

## Assignment and calendar parsing

A student can paste instructions or upload a selectable-text PDF. The parser reads each page separately, carries the course heading forward and groups assignment headings with their supporting lines. Each candidate includes the source filename, page, excerpt, course, title and proposed local deadline. That gives the student a way to resolve “next Friday” without trusting the parser to infer when the instructor wrote it. A missing, ambiguous, conflicting or explicitly zoned deadline is flagged. Confirmation requires a valid deadline and an effort estimate. Only confirmed records enter memory.

Deterministic parsing makes the evidence and failure behavior reproducible and avoids sending documents to a model. It assumes readable English text in a logical order. Scans, complex tables and assignments spanning page boundaries can need manual input. The parser enforces PDF, page and text limits. React renders excerpts as text. The timezone conversion at confirmation rejects skipped or repeated local times during daylight-saving transitions.

The calendar reader expands VEVENT recurrence over the requested 14 local days. It applies recurrence exceptions, excludes cancelled and transparent events, clips to the window and merges overlapping intervals within each file. All-day events use local midnight boundaries. Stored half-open UTC intervals can be compared directly with candidate sessions. Reimporting one filename atomically replaces its previous intervals. A parse failure preserves them. The student must reimport to expand a later window.

## Memory and retrieval

SQLite keeps confirmed task evidence, fixed commitments, completed work entries and immutable schedule versions under a workspace identifier. Opening an existing Week 1 database creates the new tables. Existing tasks start with zero logged minutes. For the team app, bind the owner to the authenticated server-side session. The standalone demo uses an HTTP-only cookie.

A progress update appends an entry with a task ID, timestamp, minute count and retry ID. Within a write transaction, the service checks prior use of that ID and the remaining estimate. A retry of the same update is safe. A conflicting retry or an update exceeding the remaining work returns HTTP 409. The workspace checklist shows estimated, completed and remaining minutes, including finished assignments. For planning, skip tasks with zero remaining minutes.

The agent can call `search_tasks(owner, query, course)` or GET `/api/intake/search?q=...&course=...`. Search indexes only the current workspace's confirmed titles and excerpts, tokenizes the query as literal words, and returns ranked task IDs. A temporary FTS5 index avoids stale search records and fits the small task limit. The scheduler reads remaining effort and busy intervals through `planning_inputs(owner)`.

### Schedule history integration

After the solver and independent validator succeed, the team backend should call `save_validated_plan(owner, request_id, sessions)`. Supply a stable UUID per planning operation and a list of `intake.api.Session` records with task UUID, title and offset-qualified start/end. For example:

```python
from intake.api import Session, save_validated_plan

sessions = [Session.model_validate(row) for row in validated_sessions]
version = save_validated_plan(owner, planning_request_id, sessions)
```

Each version stores a snapshot, including task titles, so subsequent edits preserve what earlier plans displayed. Reusing a request ID returns its version for identical data and rejects a changed payload. The history view lists newest versions first with local session times. Only the trusted backend writes history. Recording a version assumes the caller already validated scheduling constraints and grants no export approval. No solver was present on main when the Person 1 integration was built.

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
