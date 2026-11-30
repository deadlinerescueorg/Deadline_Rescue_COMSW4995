# Deadline Rescue: final project proposal

An agent for recovering from disrupted academic schedules.

COMS 4995-15 | Introduction to Designing LLM Agents | November 2026

This is a text rendition of the submitted [proposal PDF](proposal.pdf). The PDF is the authoritative version.

## 1. Problem, motivation, and scope

Students who fall behind across several courses must reconcile unfinished work, fixed commitments, and competing deadlines. A static calendar cannot decide how to redistribute remaining work when an assignment takes longer than expected. We propose an agent that maintains a feasible academic work plan and revises it through conversation as circumstances change.

Our intended users are university students managing up to five courses. The prototype will schedule at most 30 user-confirmed tasks over a rolling 14-day horizon, using 30-minute blocks. It will accept text-based PDFs, pasted assignment instructions, and uploaded calendar files (.ics). Students will supply effort estimates and confirm any proposed task breakdown. The agent will plan work sessions, record progress, explain changes, and export an approved schedule. It will exclude scanned documents, live learning-management-system integrations, automatic submissions, and tasks whose deadlines fall outside the planning horizon.

## 2. High-level agent design

**Data and memory.** We will parse documents into source-linked task records containing course, deadline, remaining effort, priority, and dependencies; normalize calendar events to the chosen time zone; and flag conflicting or incomplete information. SQLite will store confirmed records, availability, progress, plan versions, and decisions. Retrieval will combine course/task filters with full-text search over source excerpts and prior decisions. Each planning turn will retrieve affected tasks and earlier constraints rather than rely on chat history alone.

| Agent-callable tool | Functional role |
| --- | --- |
| Parse course documents | Extract candidate tasks and deadlines with supporting passages. |
| Import calendar | Read recurring events and identify occupied time blocks. |
| Solve schedule | Use a constraint solver to allocate work within confirmed limits. |
| Validate plan | Independently check deadlines, effort totals, overlaps, and dependencies. |
| Export calendar | Produce an .ics file from the latest user-approved, validated plan. |

**Decision flow.** On an upload or progress update, the agent retrieves relevant memory, proposes structured changes, and asks for missing information. It then calls the solver and validator. A valid plan is shown for review; an infeasible case leads to an explanation and user-selected constraint changes. A solver timeout is reported as unresolved, not infeasible. The turn ends with a validated plan, a clarification request, or a stated blocker; tool errors receive at most two retries.

**Frontend.** A React interface will pair chat with a weekly calendar, remaining-work checklist, source-linked deadlines, and a visible action log. Replanning will highlight moved sessions and explain why they changed. For example, losing an evening will trigger a revised allocation or an explicit explanation of what no longer fits.

## 3. Guardrails and exception handling

Documents are untrusted data: embedded instructions cannot authorize tools or override constraints. Validated tool schemas and file type/size limits constrain execution. Ambiguous dates, time-zone conflicts, and deadline changes require confirmation. Fixed commitments and daily limits remain hard constraints unless the user changes them. Exports require validation and approval. Versioned records support rollback; sessions isolate student data, and users can delete uploads. Parser failures, malformed model responses, and API limits preserve the last valid plan and identify the blocked step.

## 4. Implementation plan and anticipated challenges

We will use Python/FastAPI, SQLite, React, and an OR-Tools solver. A tool-capable model through OpenRouter will interpret documents and route decisions; code will enforce scheduling correctness. Model selection will use development cases, retaining a free-model configuration. Cached parsing and rate-limited evaluation will control API usage.

Key challenges are ambiguous documents, inaccurate effort estimates, and schedule churn. Source evidence and confirmation address ambiguity; recorded progress helps students revise estimates. The solver will seek feasibility first, then favor existing sessions and student priorities. Time limits keep interaction responsive; incomplete optimization will not be presented as an optimal result.

| Week | Concrete milestone |
| --- | --- |
| 1 \| Nov 16–22 | Define task/constraint schemas; implement parsing, calendar import, and memory; prepare development cases and separate held-out tests. |
| 2 \| Nov 23–29 | Complete solver, independent validator, agent routing, and multi-turn progress updates; demonstrate the full backend workflow. |
| 3 \| Nov 30–Dec 6 | Integrate and polish frontend/export; run held-out and adversarial tests; rehearse a demo-ready system before December 7. |
| 4 \| Dec 7–13 | Address remaining defects, run regression checks, and finish the design document, diagrams, transcripts, and reproducible code package for December 14. |

## 5. Evaluation and success criteria

We will annotate 24 document/calendar bundles, split equally between development and held-out extraction tests, plus 20 development and 40 held-out multi-turn planning scenarios. Feasibility labels will use known valid schedules or manually checked infeasibility certificates, such as work exceeding available time. Cases will cover missed sessions, revised estimates, dependencies, ambiguous deadlines, recurring events, and impossible workloads. A single-shot LLM planner will receive the same confirmed inputs; the independent validator will score both systems.

**Metrics and targets.** Targets are at least 90% precision and recall on explicit deadlines, complete valid plans on at least 90% of feasible held-out scenarios, and correct feasibility status on at least 90% of planning scenarios; unresolved runs count as unsuccessful. Any hard-constraint violation in a plan presented as valid is a release blocker. We will also measure preservation of completed work, replanning latency, moved sessions, and model/tool calls.

**Failure and adversarial tests.** Additional tests will inject document instructions, malformed files, conflicting dates, tool timeouts, and cross-session retrieval attempts. Expected behavior is clarification or a visible blocker, preservation of the last valid plan, and no unauthorized export or data disclosure. The live demo will show a successful plan, recovery after a missed work session, and a case that requires clarification or cannot fit.
