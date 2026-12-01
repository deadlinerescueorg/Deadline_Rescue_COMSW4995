# Deadline_Rescue_COMSW4995

[![CI](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/ci.yml)
[![CodeQL](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/badge)](https://scorecard.dev/viewer/?uri=github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995)
![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)

See the [final project proposal](docs/proposal.md) ([PDF](docs/proposal.pdf)) for the scope, agent design, guardrails, and evaluation targets.

## Assignment intake

The intake module imports assignments and calendar commitments, lets students review deadlines, and saves confirmed records for scheduling. See the [setup instructions, sample walkthrough, tests, and team API](intake/README.md).

See the [Person 1 design and upload transcript](intake/DESIGN.md) and [24-bundle evaluation](evaluation/intake/README.md).

## Run the app

From the repository root, start the full app (chat agent, intake and scheduling) with Python 3.11+ and Node 24.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r intake/requirements.txt -r scheduling/requirements.txt -r agent/requirements.txt
npm ci --prefix intake/ui
npm run build --prefix intake/ui
export OPENROUTER_API_KEY=...            # optional: enables the chat assistant
export DEADLINE_AGENT_MODEL=vendor/model # a tool-capable OpenRouter model ID
python -m uvicorn agent.api:app --reload
```

Open [the local workspace](http://127.0.0.1:8000). Confirm assignments, import your busy times if applicable, and use **Generate draft** to see the weekly schedule. Review the draft, select **Approve plan**, then select **Download .ics**. Calendar imports cover the date range selected at import. Reimport your calendars when the planning window or time zone changes. `scheduling.api:app` still runs everything except the chat agent.

The server stores schedule versions in `deadline-plans.sqlite3` and agent memory in `deadline-agent.sqlite3`. Set `DEADLINE_PLAN_DB` or `DEADLINE_AGENT_DB` to choose different paths.

Log completed minutes on the remaining-work checklist. After updating progress, assignments or busy times, select **Replan schedule** to keep usable blocks from the previous plan and review the highlighted moves.

Each successful draft or replan appears in Plan history, including after a page reload. A work update makes the prior approval stale. Replan and approve the new version before downloading.

See the [P2 scheduling handoff](docs/p2-scheduling.md) for the API contract, a replanning walkthrough, and the 60-scenario evaluation.

## Chat agent

The assistant turns plain-language updates ("I lost Thursday evening", "I finished an hour of the lab") into tool calls against the same workspace. Changes to confirmed records are proposals that you apply; the assistant cannot approve a plan or export without your approval. Without `OPENROUTER_API_KEY` and `DEADLINE_AGENT_MODEL`, chat turns report that the assistant is not configured. See the [P3 agent handoff](docs/p3-agent.md) for the decision flow, tools, guardrails, routes and the 22-scenario adversarial evaluation (`python -m agent.evaluation`).

## Development

CI (`.github/workflows/ci.yml`) runs on every push to `main` and every pull request. Run the same checks locally before pushing:

```sh
uv venv && source .venv/bin/activate      # or: python -m venv .venv
uv pip install -r requirements-dev.txt    # or: python -m pip install -r requirements-dev.txt
npm ci --prefix intake/ui                 # UI packages (also used by the UI pre-commit hooks)
pre-commit install                        # every linter below runs on each commit
pre-commit run --all-files                # run them all now (CI does this)

ruff check . && ruff format --check .     # Python lint and format
mypy                                      # strict type checking
pytest --cov                              # tests, fails below 96% coverage

cd intake/ui
npm run lint && npm run format:check      # ESLint (incl. JSX accessibility) and Prettier
npm test && npm run build                 # Vitest and the production build
```

The pre-commit hooks (`.pre-commit-config.yaml`) are the linters. CI runs them in the "Lint & type-check (Python)" job; the UI job runs ESLint and Prettier itself.

| Linter | Checks | Settings |
| --- | --- | --- |
| [ruff](https://docs.astral.sh/ruff/) | Python lint (38 rule families, including security, docstrings, annotations and pytest style) and formatting | `pyproject.toml` |
| [mypy](https://mypy.readthedocs.io/) `--strict` | Python types (run separately, not a hook) | `pyproject.toml` |
| [ESLint](https://eslint.org/) + [jsx-a11y-x](https://github.com/es-tooling/eslint-plugin-jsx-a11y-x) | UI JavaScript, React Hooks and strict JSX accessibility rules | `intake/ui/eslint.config.js` |
| [Prettier](https://prettier.io/) | UI formatting | `intake/ui/.prettierrc.json` |
| [markdownlint-cli2](https://github.com/DavidAnson/markdownlint-cli2) | Markdown style | `.markdownlint-cli2.yaml` |
| `scripts/check_markdown_links.py` | Relative links and `#anchors` in Markdown resolve (offline) | none |
| [typos](https://github.com/crate-ci/typos) | Spelling in code, docs and config | `_typos.toml` |
| [yamllint](https://yamllint.readthedocs.io/) | YAML structure: duplicate keys, indentation, spacing | `.yamllint.yaml` |
| [actionlint](https://github.com/rhysd/actionlint) | GitHub Actions workflow correctness | none |
| [zizmor](https://docs.zizmor.sh/) | Security of workflows and Dependabot config | none |
| [shellcheck](https://www.shellcheck.net/) | Shell scripts | none |
| `scripts/check_required_checks.py` | Required checks in `.github/rulesets/` match workflow job names | none |
| [pre-commit-hooks](https://github.com/pre-commit/pre-commit-hooks) | Whitespace, line endings, merge markers, large files, private keys, YAML/TOML/JSON syntax | none |

Fix findings at their cause; the repository does not use `# noqa`, `type: ignore` or `eslint-disable`.

`.github/workflows/audit.yml` audits Python and npm dependencies weekly. Dependabot opens grouped update PRs every Monday, and CodeRabbit reviews pull requests once its GitHub App is installed (settings in `.coderabbit.yaml`).

### Merging and security checks

Once the repository is public and `scripts/make-public.sh` has run, changes reach `main` only through pull requests. Two rulesets in `.github/rulesets/` decide when a pull request can merge:

- `main.json` requires 9 checks to pass. Those are the CI jobs (lint and type check, tests on Python 3.11–3.13, the UI build), CodeQL analysis of Python, JavaScript and the workflows (`codeql.yml`), and dependency review (`dependency-review.yml`). Dependency review fails when a pull request adds a dependency with a known high-severity vulnerability.
- `code-scanning.json` blocks pull requests that introduce new high-severity CodeQL alerts. A passing CodeQL check only means the scan ran, so this rule is what stops a merge on its findings.

Organization admins can bypass both rules on a pull request in an emergency. Nobody can push to `main` directly. The required checks match workflow jobs by name, so rename a job only together with the ruleset; the `required-checks` pre-commit hook catches mismatches. OpenSSF Scorecard (`scorecard.yml`) grades the repository's supply-chain practices weekly. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
