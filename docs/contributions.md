# Contributions

Who built what, from git history and the handoff docs
([intake](intake.md), [scheduling](scheduling.md), [agent](agent.md)).

| | Trisha Raji Srikanth | Yicheng Liu | Kaitlyn Bassford |
| --- | --- | --- | --- |
| GitHub | @TrishaSrikanth-459 | @TIMETSS | @dpologdvinity |
| Area | Person 1: intake and memory | Person 2: scheduling | Person 3: agent, UI, integration |
| Commits (non-merge) | 3 | 25 | 404 |
| Merge commits authored | 2 | 0 | 147 |
| Active dates | 2026-11-22 to 2026-11-30 | 2026-11-25 to 2026-11-26 | 2026-11-23 to 2026-12-04 |

## Main modules and features

**Trisha Raji Srikanth.** `intake/`: assignment and document parsing
(`documents.py`, `calendars.py`), the intake API (`api.py`), SQLite
persistence and its tests, assignment progress and plan history, and the
24-bundle intake evaluation in `evaluation/intake/`. Initial repository
commit.

**Yicheng Liu.** `scheduling/`: CP-SAT feasibility solver, independent
schedule validator, study windows, daily limits and prerequisites, replanning
that preserves completed and existing work, versioned drafts and approval,
`.ics` export, the confirmed-intake adapter, and the 60-scenario two-turn
planning evaluation. Matching UI pieces under `intake/ui` (weekly schedule,
moved-block highlighting, draft and approval views).

**Kaitlyn Bassford.** `agent/` (decision loop, tools, guardrails, identity and
workspaces, bring-your-own-key providers, proposals, extensions), the React UI
(`ui/`, which grew out of `intake/ui`), the adversarial agent evaluation, and
integration across the three areas. Later work on top of the other areas
(for example check-ins, pace learning, the calendar feed, triage and
long-horizon pacing, and intake splitting and reading improvements), plus
the design document, README, scripts, tests, CI and repository settings.

## How the numbers were counted

- `git log --no-merges --author=<name>` on `main` at 496844a. Dependabot
  (7 commits) is excluded.
- Each person appears under one author identity. Kaitlyn's earlier commits
  used the short name "Kaitlyn"; `.mailmap` maps them to "Kaitlyn Bassford"
  (same email). Yicheng's commits are authored as "TIME__" (GitHub account
  @TIMETSS).
- Merge commits are listed separately. 92 of Kaitlyn's were made by GitHub's
  merge button. Pull requests #1 to #26 were opened from branches in the
  `TrishaSrikanth-459` repository and merged by Kaitlyn.
- Commit counts reflect git authorship only. They do not capture review,
  design discussion, or work committed under another person's name.
- Line counts are omitted.

## Process

Changes land on `main` through pull requests. Required CI checks must pass
and CodeRabbit reviews each pull request.
