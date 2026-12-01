# Deadline Rescue · Assignment intake

Students can paste instructions or upload a selectable-text PDF, compare draft assignments with the source, correct them, supply effort estimates, and explicitly confirm the batch. Calendar imports populate fixed commitments for a selected 14-day window.

## Run locally

From the directory containing the `intake/` package, use Python 3.11+ and Node 24+ (`intake/ui/package.json` `engines`; `intake/ui/.nvmrc` pins it).

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r intake/requirements.txt
npm ci --prefix intake/ui
npm run build --prefix intake/ui
python -m uvicorn intake.api:app --reload
```

Open <http://127.0.0.1:8000>. The built React interface and API use the same origin. No model key is required. Set `DEADLINE_DB` to choose the SQLite path. The default is `deadline.sqlite3` in the working directory. Keep it a separate file from `DEADLINE_PLAN_DB` and `DEADLINE_AGENT_DB`: intake and scheduling each track their schema version in the file's `PRAGMA user_version`, so a shared file would make one package skip the other's migrations. Browser workspaces use an HTTP-only, `SameSite=Strict` cookie. It is re-issued on every request and expires after 180 days without a visit. For HTTPS deployment set `COOKIE_SECURE=1` and use the team's authenticated session dependency.

### Interface development

For hot reload while editing the React code, keep the API running on port 8000 (as above, or `python -m uvicorn agent.api:app --reload` for the full app with scheduling and the assistant) and start Vite in a second terminal:

```sh
npm run dev --prefix intake/ui
```

Open the URL Vite prints (usually <http://localhost:5173>). `intake/ui/vite.config.js` proxies `/api` to <http://127.0.0.1:8000>, so cookies and the `X-Requested-With` header that every write carries work without CORS settings.

The page leads with a one-sentence summary of where the student stands (`src/summary.js`) and the single next step, then three steps: **Add work** (paste text or drop a PDF, optionally an `.ics` calendar), **Check details** (only unclear deadlines and missing estimates are highlighted) and **Your plan** (approve and download; the week is a time grid with merged blocks, busy times and deadlines, or a one-day agenda below 700px). Finished steps fold to one line. The planning assistant sits beside the flow at 1100px and wider and behind a tab on phones. Time zone, first day, study limits, imported calendars, plan history and deleting all data live in the **Settings** drawer. Found assignments that are not saved yet survive a reload (`localStorage`, `src/persist.js`), and so does the latest unapproved draft (restored from plan history when its sessions have not started). Assistant replies render as Markdown without raw HTML, images or non-web links (`src/MessageBody.jsx`). When a plan cannot fit, the panel offers one-click changes (a higher daily limit, wider study hours) or a prefilled question for the assistant. Controls for optional routes (study limits, removing assignments or calendars, deleting all data) hide themselves when the server answers 404/405, so the standalone intake server still works.

Fonts are self-hosted from npm (OFL): Newsreader for headings and Lexend for everything else. Light and dark themes follow the system setting, and motion is limited to the summary settling in and the drawer opening, both skipped under `prefers-reduced-motion`.

## Try the development example

1. Upload `intake/examples/assignments.pdf`, or paste the contents of the matching text file. Choose America/New_York.
2. Compare each draft with its excerpt. Problem Set 3 is due November 29, 2026 at 5 PM. The checkpoint says “next Friday,” so supply a specific date and time. Enter each effort estimate and confirm.
3. Import `intake/examples/classes.ics` with November 22, 2026 as the first day. Expect three 10:00–11:15 AM meetings on November 23, November 30 and December 2. November 25 is excluded.
4. Reload the page. Confirmed tasks and busy intervals persist in the same browser workspace.

## Team integration

Person 3's `agent.api:app` mounts this app through the scheduling app and resolves every owner through the shared `workspace` dependency (see the [agent handoff](../docs/p3-agent.md)). Its tools call `intake.documents.extract(pages, source)` for evidence-linked drafts, `import_calendar` for attached calendars, and `record_work` and `confirm` when a student applies a proposal. `extract` and `busy_intervals` are pure functions that do not modify memory.

Person 2 can read `planning_inputs(owner)` with the trusted identifier supplied by the server, or use the workspace endpoint in the same browser session. `tasks[].due` and busy `start/end` are UTC ISO 8601 strings. Busy intervals are half-open. Intervals from different files can overlap. Effort is in minutes. The scheduler should filter by its own horizon and round required work up to 30-minute blocks.

| Method and path under /api/intake | Input | Result |
| --- | --- | --- |
| POST /parse/text | JSON with `text` and optional `timezone` (the workspace's IANA zone) | Editable candidate list |
| POST /parse/pdf | Multipart `file` and optional `timezone` field | Candidates with filename, page and excerpt |
| POST /confirm | JSON with timezone and reviewed tasks | Atomic upsert by workspace and candidate UUID |
| POST /calendar | Multipart file, start (YYYY-MM-DD), timezone | `{count, source, replaced}`. Replaces the same filename's busy intervals after successful parsing; `replaced` is true when a calendar with that filename already existed |
| POST /tasks/{task_id}/work | JSON with entry_id (retry UUID) and minutes | Log partial or completed work |
| GET /workspace | Workspace cookie | Tasks with remaining effort, busy intervals, calendar windows and plan versions |
| GET /search | q and optional course | Ranked task IDs matching title or source evidence |
| DELETE /tasks/{task_id} | Task UUID | 204 after deleting the task and its logged work; 404 if it is not in this workspace |
| DELETE /calendars/{source} | Stored base filename, percent-encoded | 204 after deleting that calendar's window and busy intervals; 404 if unknown |
| DELETE /workspace | Workspace cookie | 204 after deleting every intake record for the workspace (tasks, work, busy intervals, calendars, legacy plan snapshots); the response expires the cookie so the next request starts a fresh workspace |

Served alone, `DELETE /workspace` clears intake data, which is all this server stores. In the full app (`agent.api:app`) the same path deletes agent memory (`DEADLINE_AGENT_DB`), then scheduling plan versions, approvals and study limits (`DEADLINE_PLAN_DB`), then intake records; `scheduling.api:app` alone deletes scheduling and intake data. The stores are separate files, so a store error answers 503 and keeps the cookie; intake goes last, so a retry finishes the delete. Chat-turn rate-limit timestamps (no content) are kept. In sign-in mode the owner stays the same, so deleting cannot reset that user's turn allowance; a cookie workspace gets a new owner and a fresh allowance anyway (as it does when a client drops its cookie), which `DEADLINE_AGENT_DAILY_TURNS` bounds.

Calendar imports keep replace-by-filename semantics: importing `classes.ics` twice keeps only the second import. Two different calendars that share a filename therefore overwrite each other, so the UI should warn when `replaced` is true.

### Limits

| Limit | Value | Response |
| --- | --- | --- |
| Pasted text | 80,000 characters | 422 |
| PDF upload | 5 MiB, 50 pages, 80,000 extracted characters | 413 / 422 |
| PDF content streams | 512 KiB decoded per page, 4 MiB per file | 422 (“Page N is too complex”) |
| PDF reading time | 15 s wall clock in a child process | 422 |
| Calendar upload | 1 MiB, 1,500 events | 413 / 422 |
| Calendar recurrence work | 200,000 rule periods walked from each DTSTART (or up to `COUNT`), summed over the file | 422 |
| Calendar expansion time | 10 s wall clock in a child process | 422 |
| Parser child memory | 256 MiB of address space past the child's starting size, per PDF or calendar child (where the OS enforces `RLIMIT_AS`, such as Linux) | 422 |
| Parser child start | A child that the OS refuses to start (out of processes or memory) | 422, "The server is busy. Retry in a moment." |
| Calendars per workspace | 20 filenames (replacing an existing filename is always allowed) | 422 |
| Confirmed tasks per workspace | 30 | 422 |
| Declared request body | 5 MiB + 64 KiB (`Content-Length`, checked before the body is parsed) | 413 |

PDF reading and calendar expansion run in a child process (`intake/sandbox.py`, started from a `forkserver`) that is killed when its time limit is reached, because a few kilobytes of hostile input can otherwise occupy a CPU for minutes. Each child also caps how far its address space may grow past its starting size (a fork-server child re-imports the parent's `__main__`, so that size depends on the entry point), so a PDF stream that inflates to tens of megabytes fails alone instead of adding up across concurrent uploads. Request bodies are capped at `MAX_BODY_BYTES`: a larger declared `Content-Length` is refused before reading, and a chunked body is counted as it streams in and refused with 413 once it passes the cap. A production deployment should still rate-limit upload routes at the reverse proxy.

The SQLite schema is versioned with `PRAGMA user_version`. `intake.api.migrate` upgrades older databases in place on first use, and INSERT statements name their columns, so later migrations can add columns safely. A database written by a newer release is refused rather than downgraded.

The offline extractor recognizes common assignment headings, due cues, course codes at the start of a line and explicit English month or ISO dates with a local time. Times may follow the date (“Nov 29, 2026 at 11:59 p.m.”) or precede it (“11:59 PM on Nov 29, 2026”), and `noon` is understood. A time without AM/PM is only pre-filled when it is clearly 24-hour (13:00 or later, a leading zero such as 09:00, or any time after an ISO date). Otherwise, and for “midnight”, relative dates, missing years/times and conflicting dates, the deadline is left blank with a note to review. A deadline in a named zone (“5 PM ET”, “11 PM PST”, “(Eastern)”, “17:00 UTC”, “+05:30”) is converted to the workspace zone when the request includes `timezone`, and the note names both zones. “ET”, “Eastern” and “Eastern Time” follow daylight saving on that date; “EST” or “EDT” (likewise Central, Mountain and Pacific) only convert when they match it, because sources often write “EST” all year. Without `timezone`, for a mismatched abbreviation, or when either local time falls in a skipped or repeated daylight-saving hour, the deadline is left for review. An effort estimate with a cue (“Expect about 4 hours”, “should take 2-3 hours”, “Estimated time: 90 minutes”, “~3 hrs”) pre-fills `minutes`; a range uses its upper bound, and conflicting, zero or over-two-week estimates are left blank. Durations without a cue, such as “within 48 hours” or “30 minutes before your section”, are ignored. A date-only deadline is rejected at confirmation (422) instead of becoming midnight. Scans need pasted text. Complex layouts can require manual corrections. Raw uploads and calendar descriptions are discarded. The saved source excerpt remains visible to the student.

Calendar support includes weekly/daily recurrence, exclusions, exceptions, all-day events, floating times in the chosen zone, and time-zone-aware events. Transparent/canceled events do not block time. Subdaily recurrence rules are rejected. Reimport the calendar when the planning window moves.

## Run regression tests

```sh
python -m pip install -r requirements-dev.txt
python -m pytest --cov          # or: python -m unittest discover -v -s intake/tests
npm test --prefix intake/ui     # interface tests: API client, helpers and React components (Vitest + Testing Library)
```

These development tests cover source evidence, both upload formats, multi-page page attribution, clock and time-zone ambiguity, atomic confirmation, repeat submissions, deletion and browser-workspace isolation, cookie attributes, calendar reimport and limits, recurrence exclusions and overrides, transparency, daylight-saving transitions, extreme UTC offsets, schema migration and the hostile-input time limits. See the [extraction evaluation](../evaluation/intake/README.md) (24 development/held-out bundles plus a 10-bundle stress split) and [memory design, history integration and upload transcript](DESIGN.md).
