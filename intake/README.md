# Deadline Rescue · Assignment intake

Students can paste instructions or upload a selectable-text PDF, compare draft assignments with the source, correct them, supply effort estimates, and explicitly confirm the batch. Calendar imports populate fixed commitments for a selected 14-day window.

## Run locally

From the directory containing the `intake/` package, use Python 3.11+ and Node 22.13+ (`intake/ui/.nvmrc` pins Node 24).

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r intake/requirements.txt
npm ci --prefix intake/ui
npm run build --prefix intake/ui
python -m uvicorn intake.api:app --reload
```

Open http://127.0.0.1:8000. The built React interface and API use the same origin. No model key is required. Set `DEADLINE_DB` to choose the SQLite path. The default is `deadline.sqlite3` in the working directory. Browser workspaces use an HTTP-only cookie. For HTTPS deployment set `COOKIE_SECURE=1` and use the team's authenticated session dependency.

### Interface development

For hot reload while editing the React code, keep the API running on port 8000 (as above, or `python -m uvicorn agent.api:app --reload` for the full app with scheduling and the assistant) and start Vite in a second terminal:

```sh
npm run dev --prefix intake/ui
```

Open the URL Vite prints (usually http://localhost:5173). `intake/ui/vite.config.js` proxies `/api` to http://127.0.0.1:8000, so cookies and the `X-Requested-With` header that every write carries work without CORS settings.

The page has three areas: intake (paste or upload, calendar import, review), a planning region (planning window, draft/replan/approve, explanation and weekly calendar on the left, the planning assistant on the right; stacked below 1000px wide), and saved data (checklist, study limits, busy times, plan history, delete all data). Controls for optional routes (study limits, removing assignments or calendars, deleting all data) hide themselves when the server answers 404/405, so the standalone intake server still works.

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
| POST /parse/text | JSON with text | Editable candidate list |
| POST /parse/pdf | Multipart file | Candidates with filename, page and excerpt |
| POST /confirm | JSON with timezone and reviewed tasks | Atomic upsert by workspace and candidate UUID |
| POST /calendar | Multipart file, start (YYYY-MM-DD), timezone | Replaces the same filename's busy intervals after successful parsing |
| POST /tasks/{task_id}/work | JSON with entry_id (retry UUID) and minutes | Log partial or completed work |
| GET /workspace | Workspace cookie | Tasks with remaining effort, busy intervals and plan versions |
| GET /search | q and optional course | Ranked task IDs matching title or source evidence |

The offline extractor recognizes common assignment headings, due cues, course codes and explicit English month or ISO dates with a local time. Relative dates, missing years/times, and conflicting dates require review. Scans need pasted text. Complex layouts can require manual corrections. Raw uploads and calendar descriptions are discarded. The saved source excerpt remains visible to the student.

Calendar support includes weekly/daily recurrence, exclusions, exceptions, all-day events, floating times in the chosen zone, and time-zone-aware events. Transparent/canceled events do not block time. Subdaily recurrence rules are rejected. Reimport the calendar when the planning window moves.

## Run regression tests

```sh
python -m pip install -r requirements-dev.txt
python -m pytest --cov          # or: python -m unittest discover -v -s intake/tests
npm test --prefix intake/ui     # interface tests: API client, helpers and React components (Vitest + Testing Library)
```

These development tests cover source evidence, both upload formats, ambiguity, atomic confirmation, repeat submissions, browser-workspace isolation, calendar reimport, recurrence exclusions, transparency and daylight-saving transitions. See the [24-bundle results](../evaluation/intake/README.md) and [memory design, history integration and upload transcript](DESIGN.md).
