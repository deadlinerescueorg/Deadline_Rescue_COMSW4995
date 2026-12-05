# Architecture overview

One page for graders. The full design, threat models and results are in
[design.md](design.md); this page is the map.

Deadline Rescue turns course documents into a study plan the student approves.
Three FastAPI parts (agent, scheduling, intake) share one server and one
workspace owner, and each has its own SQLite file. The model only reads text and
proposes. Code does everything else.

## System

```mermaid
flowchart LR
    subgraph Browser["Browser: React UI (ui/src)"]
        UI["Plan week grid, review drafts,<br/>chat, settings, check-ins"]
        Themes["Mode and palette themes<br/>(theme.js)"]
        Key["Student's own key<br/>(modelKey.js)"]
    end

    subgraph Server["uvicorn agent.api:app, one workspace owner"]
        Agent["agent.api: /api/agent<br/>turn loop, read-only tools,<br/>proposals"]
        Sched["scheduling.api: /api/scheduling<br/>solver, validator, approval"]
        Intake["intake.api: /api/intake<br/>parsers, confirm, search"]
        Agent -- mounts --> Sched
        Sched -- mounts --> Intake
    end

    DB3[("deadline-agent.sqlite3<br/>chat, decisions, proposals")]
    DB2[("deadline-plans.sqlite3<br/>plan versions, approvals")]
    DB1[("deadline.sqlite3<br/>tasks, busy time, documents")]
    Agent --- DB3
    Sched --- DB2
    Intake --- DB1

    Key -- "X-Model-Provider, X-Model-Name,<br/>X-Model-Key (per request)" --> Agent
    Agent -- "allowlisted endpoint only" --> LLM["Student's Gemini or<br/>OpenRouter model"]
    NoKey["No server-side key<br/>is used for user chat"] -. "never" .-> LLM

    subgraph Extract["Grounded extraction (intake/assisted.py)"]
        direction LR
        Q["Model quotes<br/>the document"] --> V["Verbatim check<br/>of quote and date text"]
        V --> P["Our own date parser<br/>(intake/when.py)"]
        P --> D["Drafts the student<br/>confirms"]
        R["Rules reader fallback<br/>(no key, or model fails)"] --> D
    end
    Intake --> Extract
    Extract -. "model call" .-> LLM

    subgraph Plan["Planning (scheduling/)"]
        direction LR
        S["Min-cost flow or CP-SAT<br/>solver.py"] --> Val["Independent validator<br/>validation.py"]
        Val --> Gate["Approval gate<br/>approve_version"]
    end
    Sched --> Plan

    subgraph QA["Syllabus Q&A"]
        direction LR
        FTS["FTS5 retrieval<br/>intake/lexical.py"] --> Cite["cite_quotes: verbatim<br/>verified citations"]
    end
    Agent --> QA

    Gate --> Ics["Calendar export<br/>.ics (export.py)"]
    Gate --> Feed["Secret-URL feed<br/>/api/scheduling/feed/token.ics"]
    Feed --> CalApp["Student's calendar app"]

    subgraph Eval["Evaluation harnesses (evaluation/)"]
        E1["intake"]
        E2["scheduling"]
        E3["agent adversarial"]
        E4["retrieval"]
        E5["real-model runs"]
    end
    Eval -. "drive the same code,<br/>scripted or real model" .-> Server
    UI -- HTTPS --> Agent
```

The browser has light, dark and four palette themes. On main it has no focus
timer and no installable shell, so the diagram does not show them. The calendar
feed is a polled subscription, not a push stream. The `real-model` folder holds
dated records of live runs; there is no `evaluation/agent/live`.

## One chat turn

```mermaid
sequenceDiagram
    actor S as Student
    participant UI as React UI
    participant L as Turn loop (agent/loop.py)
    participant M as Student's model
    participant T as Tools (read-only)
    participant P as Proposals (agent/proposals.py)
    participant W as Scheduling and intake writes

    S->>UI: message, optional PDF or .ics
    UI->>L: POST /api/agent/chat with X-Model headers
    L->>M: prompt, memory fenced as untrusted data
    loop tool loop, bounded retries
        M->>L: tool call
        L->>T: run, owner and clock set by server
        T-->>L: result
        Note over L,M: guardrail: result and documents fenced as untrusted data,<br/>quotes must match the source verbatim
        L->>M: fenced result
    end
    M->>L: proposed change
    L->>P: store proposal with the task revision seen
    L-->>UI: reply and proposal card
    Note over T,P: guardrail: no tool writes and there is no approve tool
    S->>UI: explicit Apply
    UI->>P: POST /api/agent/proposals/id/apply
    P->>W: write, then validate the plan
    alt task changed since the proposal
        W-->>UI: 409, nothing written, proposal retired (ask again)
    else revision matches
        W-->>UI: validated draft, student approves it separately
    end
```

## Why it's built this way

- **The model only proposes.** Tools in `agent/tools.py` read state or create
  proposals; there is no approve tool, so a hijacked model cannot change a plan.
  Guards against prompt injection from documents.
- **Untrusted text is fenced.** `fence()` in `agent/guardrails.py` wraps
  documents, memory and earlier replies as data. The evaluation ablation shows
  the structural protections hold even with fencing off.
- **Extraction must quote.** `intake/assisted.py` keeps a model item only if its
  quote and date text occur in the document. Our own parser reads the date, and
  a rules reader takes over if the model fails. Guards against invented
  deadlines.
- **Solve, then check independently.** `scheduling/solver.py` builds the plan
  and `scheduling/validation.py` re-checks it separately. Export and the feed
  serve only an approved, still-valid plan. Guards against a solver bug or a
  stale plan reaching the student's calendar.
- **Writes are optimistic.** A proposal records the task revision the student
  saw, and `/apply` returns 409 if it changed. Guards against overwriting edits
  made in the meantime.
- **Bring your own key.** The key travels in `X-Model-*` headers for one request
  and is never stored. Providers come from an allowlist in `agent/providers.py`.
  Guards against server cost and key leakage (design.md, BYOK threat model).
- **Citations are verified.** `cite_quotes` drops any quote not found verbatim in
  the stored document, and a turn that searched documents but verified no quote
  gets a fixed "couldn't find it" reply. Guards against made-up syllabus answers.
- **Isolation and secret feed.** One owner per workspace across all three
  stores; the feed URL holds a token that is stored only as a hash. Guards
  against cross-student reads.

## Components

| Module | Responsibility | Main tests or evaluation |
| --- | --- | --- |
| `agent/loop.py`, `agent/tools.py` | Bounded tool loop, read-only tools, memory prompt | `agent/tests/test_agent_tools.py`, `evaluation/agent` |
| `agent/guardrails.py`, `agent/proposals.py` | Fencing, injection signals, proposals and revisions | `agent/tests/test_agent_guardrails.py`, `agent/tests/test_agent_api.py` |
| `agent/byok.py`, `agent/providers.py` | `X-Model-*` headers, provider allowlist | `agent/tests/test_byok.py`, `agent/tests/test_providers.py` |
| `agent/memory.py`, `agent/identity.py` | Chat and decision store, workspace owner | `agent/tests/test_agent_memory.py`, `agent/tests/test_agent_identity.py` |
| `intake/assisted.py`, `intake/when.py` | Grounded extraction, date parser, rules fallback | `intake/tests/test_assisted.py`, `evaluation/intake` |
| `intake/lexical.py`, `intake/library.py` | FTS5 retrieval over saved documents | `evaluation/retrieval`, `intake/tests/test_library.py` |
| `scheduling/solver.py` | Flow and CP-SAT planning | `scheduling/tests/test_solver.py`, `evaluation/scheduling` |
| `scheduling/validation.py` | Independent plan checker | `scheduling/tests/test_schedule_validation.py` |
| `scheduling/export.py`, `scheduling/feed.py` | `.ics` export and subscription feed | `scheduling/tests/test_export.py`, `scheduling/tests/test_calendar_feed.py` |
| `scheduling/language.py`, `scheduling/texts_*.py` | Request language, English/Spanish catalogs | `scheduling/tests/test_language.py`, `scheduling/tests/test_language_api.py` |
| `ui/src` | React UI, themes, key handling | `ui/src/*.test.jsx`, `ui/e2e` |

## Server text in English and Spanish

The UI sends `X-Chat-Language` (`en`, `es`, or the browser's tag such as
`es-MX`) on every `/api` request. `scheduling/language.py` reads it, then
`Accept-Language`, and falls back to English; endpoints receive the result
through the `RequestLanguage` dependency (or `PlanningContext.lang`). Every
sentence the server writes for the student comes from a small catalog with an
English and a Spanish template per key (`scheduling/texts_explain.py`,
`texts_whatif.py`, `texts_recap.py`, `texts_pace.py`, `texts_errors.py`,
`intake/texts_errors.py`, `agent/texts_errors.py`, `agent/messages.py`); a
test checks that both languages have the same keys and placeholders. The
English templates are the original wording, so English output is unchanged.
Explanations are never stored: they are derived from the stored plan on each
read, so a saved plan reads in either language. Errors raised as
`LocalizedHTTPException` keep their English `detail` in code, and a handler
installed on each app answers in the request's language. The model's tools,
the evaluations and the calendar files stay in English.
