# Deadline_Rescue_COMSW4995

## Assignment intake

The Week 1 intake module imports assignments and calendar commitments, lets students review deadlines, and saves confirmed records for scheduling. See the [setup instructions, sample walkthrough, tests, and team API](intake/README.md).

## Scheduling preview

After installing the development dependencies and UI packages, build the UI and start the combined server from the repository root.

```sh
npm run build --prefix intake/ui
python -m uvicorn scheduling.api:app --reload
```

Open [the local workspace](http://127.0.0.1:8000). Confirm assignments, import your busy times if applicable, and use **Generate draft** to see the weekly schedule. Review the draft, select **Approve plan**, then select **Download .ics**. Calendar imports cover the date range selected at import. Reimport your calendars when the planning window or time zone changes.

The combined server stores schedule versions in `deadline-plans.sqlite3`. Set `DEADLINE_PLAN_DB` to choose a different path.

After updating assignments or busy times, select **Replan schedule** to keep usable blocks from the previous plan and review the highlighted moves.

See the [P2 scheduling handoff](docs/p2-scheduling.md) for the API contract, a replanning walkthrough, and the 60-scenario evaluation.

## Development

CI (`.github/workflows/ci.yml`) runs on every push to `main` and every pull request. Run the same checks locally before pushing:

```sh
uv venv && source .venv/bin/activate      # or: python -m venv .venv
uv pip install -r requirements-dev.txt    # or: python -m pip install -r requirements-dev.txt
npm ci --prefix intake/ui                 # UI packages (also used by the UI pre-commit hooks)
pre-commit install                        # ruff, Prettier, ESLint and YAML checks on each commit

ruff check . && ruff format --check .     # Python lint and format
mypy                                      # strict type checking
pytest --cov                              # tests, fails below 96% coverage

cd intake/ui
npm run lint && npm run format:check      # ESLint and Prettier
npm test && npm run build                 # Vitest and the production build
```

`.github/workflows/audit.yml` audits Python and npm dependencies weekly. Dependabot opens grouped update PRs every Monday, and CodeRabbit reviews pull requests once its GitHub App is installed (settings in `.coderabbit.yaml`).
