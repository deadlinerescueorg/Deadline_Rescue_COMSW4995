# P2 scheduling handoff

## How the planner works

`ScheduleRequest` defines 14 local calendar days starting at `start_date` in an IANA time zone. The solver places 30-minute study blocks using UTC instants. Local day boundaries determine the daily budgets, including on daylight-saving transitions. Work already recorded as complete uses part of the corresponding local day's budget. Each task's remaining estimate rounds up to whole blocks and already reflects any recorded progress.

CP-SAT creates a Boolean variable for each eligible task and block. It assigns exactly the required number of blocks to each task and at most one task to each block. Every block must start at or after the server clock, fit in any supplied study windows, avoid busy times, and end by the confirmed due time. Every unfinished prerequisite must finish before dependent work starts. An independent validator checks the resulting schedule against these rules and checks task references, duplicate blocks, and block alignment before the app saves or displays it. Calendar export validates the stored schedule again.

Replanning maximizes the number of prior future blocks that retain the same task and UTC start. It preserves confirmed completion records and reports moved, added, and removed future blocks. The solver first satisfies the hard constraints. The retention objective determines which valid schedule it prefers.

| Result | Meaning |
| --- | --- |
| `feasible` | A complete schedule passed independent validation. This includes a first plan with no retention objective. |
| `optimal` | A complete schedule passed validation and CP-SAT proved the best attainable retention score. |
| `infeasible` | CP-SAT proved that the constraints admit no complete schedule. |
| `unresolved` | Search ended without proving infeasibility or returning a usable schedule. |
| `solver_error` / `invalid_plan` | CP-SAT reported an unexpected status or the result failed independent validation. |

The Python API rejects malformed requests with `ValueError`. On the combined server, malformed preview settings return HTTP 422. Replanning can return HTTP 409 when revised inputs conflict with the stored request's constraints.

```mermaid
flowchart LR
    Intake[Confirmed assignments and busy intervals] --> Request[Scheduling request]
    Request --> Solver[CP-SAT solver]
    Previous[Previous plan] -->|Replan| Solver
    Solver --> Validator[Independent validator]
    Validator -->|Complete valid schedule| Draft[New draft and any changes]
    Draft --> View[Weekly calendar]
    View -->|Explicit approval| Approved[Approved version]
    Approved -->|Current inputs and revalidation| ICS[Calendar download]
```

## Integration contract

The callable planner takes confirmed inputs and leaves storage to the application. The default five-second limit applies to the CP-SAT search. See the [typed request and session models](../scheduling/models.py).

```python
def solve_schedule(
    request: ScheduleRequest,
    *,
    time_limit_seconds: float = 5.0,
    preferred_sessions: Sequence[Session] = (),
) -> SolveResult: ...


def validate_schedule(
    request: ScheduleRequest, sessions: Sequence[Session]
) -> tuple[Violation, ...]: ...


def replan_schedule(
    request: ScheduleRequest,
    *,
    previous_sessions: Sequence[Session] = (),
    time_limit_seconds: float = 5.0,
) -> ReplanResult: ...


def export_plan_ics(
    plan: StoredPlanVersion, *, owner: str, version_id: str
) -> bytes: ...
```

The combined app at `scheduling.api:app` mounts the existing intake application and serves the built React UI. It loads reviewed task IDs, due dates, estimates, and busy intervals through `intake.api.planning_inputs(owner)`. The adapter includes tasks whose deadlines fall within the selected 14 days and returns `excluded_task_ids` for the others. The server clock determines which blocks remain schedulable within that window. Both planning routes accept `{"start_date": "2026-11-25", "timezone": "America/New_York"}` in the JSON body.

| HTTP route under `/api/scheduling` | Response or action |
| --- | --- |
| `POST /preview` | Returns `start_date`, `timezone`, `result`, `excluded_task_ids`, `version_id`, and `changes`. Creates a draft ID when a validated schedule has study blocks. |
| `POST /versions/{version_id}/replan` | Loads the owned baseline and current confirmed inputs. A successful replan returns a new draft version and `changes.moved`, `changes.added`, and `changes.removed`, including when zero study sessions remain. |
| `POST /versions/{version_id}/approve` | Records approval of the exact stored draft. Returns `version_id` and the server's `approved_at` timestamp. |
| `GET /versions/latest-approved` | Returns `{ "plan": null }` or the workspace's latest independently validated approval with `version_id`, `approved_at`, `start_date`, `timezone`, `sessions`, `titles`, and `inputs_changed`. The browser uses it to restore the calendar and planning settings on refresh. |
| `GET /versions/{version_id}/calendar.ics` | Returns `text/calendar` for the latest approved, independently validated version with study sessions in the current workspace while its input fingerprint matches. |
| `GET /constraints` | Returns the workspace's declared `daily_max_minutes` (null when unrestricted) and `blocked` periods. |
| `PUT /constraints` | Replaces them. `daily_max_minutes` is a multiple of 30 from 0 to 1440. `blocked` holds up to 50 timezone-aware `{start, end, label}` periods of at most 14 days. Malformed bodies return HTTP 422. |

Declared constraints apply to every new draft and replan in the workspace. Blocked periods become busy intervals, so the solver and the independent validator both enforce them. Once a workspace has saved constraints, its current declared limit (or none, after clearing) replaces any limit carried from a replan baseline. Each PUT replaces the whole set, so two tabs editing at once keep the last write. Each draft records the fingerprint of the inputs and limits it was solved with, so editing either while the solver runs leaves that draft stale. Non-empty constraints are part of the input fingerprint, so editing them makes earlier drafts and approvals ineligible until the student replans and approves again. The server derives `owner` from the intake workspace cookie. The scheduling sidecar selected by `DEADLINE_PLAN_DB` stores plan snapshots and approval timestamps. Replanning writes a new draft while preserving the old snapshot. Each draft requires its own approval. A changed input fingerprint makes old versions ineligible for approval or download. After a refresh, an approval with changed inputs is available as a replan baseline and marked accordingly. An approved empty version has no downloadable calendar events. Calendar events use UTC timestamps and stable IDs derived from workspace, task, and block start. Event summaries use confirmed titles. Source document content stays in intake.

## Replanning walkthrough

This walkthrough was verified in Chrome against the combined app and in its HTTP integration tests. The server clock was fixed at 09:00 on November 25, 2026, in `America/New_York`. See the [browser startup steps](../README.md#scheduling-preview).

| Turn | Action | Observed result |
| --- | --- | --- |
| 1 | Confirm a 90-minute lab report due at 11:30, generate a draft, approve it, and download the calendar. Reload the page. | The approval and planning window return. Both downloads contain the same three study blocks at 09:00–09:30, 09:30–10:00, and 10:00–10:30. |
| 2 | Import a calendar event at 09:00–09:30, reload, and select **Replan schedule**. | The earlier approval is available as a baseline. The result is `optimal`. The conflicting block moves to 10:30–11:00. The UI highlights the move. The other two blocks stay in place. |
| 3 | Try downloading the new draft before approval. | HTTP 409 requests approval. The original snapshot remains stored, and its download also returns HTTP 409 because the calendar changed. |
| 4 | Approve the new draft and select **Download .ics**. | HTTP 200 returns exactly three events at 09:30–10:00, 10:00–10:30, and 10:30–11:00. The retained events keep their calendar IDs. |
| 5 | Move the due date outside the window and replan, approve, and reload again. | The new approved version has zero study sessions. It returns after reload and has no download action. |

## Evaluation

The [scenario definitions](../scheduling/evaluation_cases.py) reserve 20 cases for development and 40 for held-out evaluation. Each case has two turns, an earlier validated plan and one change to confirmed inputs or time. A separately constructed complete schedule establishes feasibility, or a capacity bound proves infeasibility. Both planners receive the same revised request, including recorded completion, and the same earlier schedule. Each gets one attempt at the second turn. The held-out split stayed out of solver tuning.

The independent validator and completed-history comparison determine whether a feasible plan is complete and valid. Unresolved outcomes count against feasibility accuracy. Move counts match unchanged future blocks by task ID and UTC interval, then pair each task's remaining old and new blocks chronologically. An unpaired block is added or removed. Elapsed blocks fall outside the movement metric. Latency measures the planning call, including CP-SAT and its in-process validation, before the benchmark scores the returned result. The p95 uses the nearest rank.

| CP-SAT measure | Development | Held out | Overall |
| --- | ---: | ---: | ---: |
| Complete valid plans among feasible cases | 12/12 | 24/24 | 36/36 |
| Correct feasibility status | 20/20 | 40/40 | 60/60 |
| Invalid schedules claimed valid | 0 | 0 | 0 |
| Cases preserving recorded completed work | 2/2 | 4/4 | 6/6 |
| Moved future blocks across valid replans | 7 | 14 | 21 |
| Median / p95 latency | 0.78 / 4.04 ms | 0.77 / 12.34 ms | 0.77 / 9.26 ms |
| Planner calls / model calls | 20 / 0 | 40 / 0 | 60 / 0 |

The held-out run met both 90% targets, with zero false-valid plans. The [case-level results](p2-evaluation-results.json) were recorded with Python 3.13.12 and OR-Tools 9.15.6755. The cases are controlled and cover several time zones, DST changes, and workloads of up to 30 tasks. The latency is a local measurement on these fixtures. Browser, storage, and network time are outside that measurement.

Run the evaluation from the repository root after installing development dependencies.

```sh
python -m scheduling.evaluation --output /tmp/p2-evaluation.json
```

The OpenRouter comparison is recorded as `not_run`. This run had no OpenRouter credentials or allocated model budget. The harness accepts `--baseline-model PROVIDER/MODEL` with `OPENROUTER_API_KEY` set. It makes one JSON-mode request per case at temperature 0, records usage and cost when the provider supplies them, and scores the output using the same rules. Automated tests exercise the integration with mocked responses. [OpenRouter chat completions API](https://openrouter.ai/docs/api/api-reference/chat/create-a-chat-completion)

## Verification and team integration

- Python 3.11, 3.12, and 3.13 each passed 124 tests with 98.84% combined branch-enabled coverage for `intake` and `scheduling`. Coverage within `scheduling` was 99.19% on Python 3.13. Ruff, pre-commit, and strict mypy passed. Node 24 passed ESLint, Prettier, all 31 UI tests, and the Vite production build. A Chrome run against standalone `intake.api:app` also verified that the recovery endpoint's HTTP 404 leaves assignment entry usable without a recovery alert.
- **Integrated intake and scheduling:** The combined server uses intake's remaining minutes after logged work, rounds once to 30-minute blocks, and enforces saved calendar coverage. Drafts and replans automatically populate the intake history view. Intake work entries measure effort; they carry no exact session start/end, so the adapter does not invent elapsed blocks. The scheduler retains explicit completed sessions, prerequisites and study windows already present on a baseline, and its daily cap unless the workspace has saved constraints. Its standalone form uses the solver defaults for new drafts.
- **P3** owns the chat and tool wiring. It needs to map authenticated identity to the same owner for intake, approval recovery, replanning, and export. It also needs to obtain explicit user approval for the exact version and route export through the server checks. The combined app currently exercises those paths with the existing intake workspace cookie. `agent.api:app` now maps a trusted identity header to that owner for all of these routes; see the [P3 agent handoff](p3-agent.md#identity-and-workspaces).
