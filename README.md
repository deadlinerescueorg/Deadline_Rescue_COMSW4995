# Deadline_Rescue_COMSW4995

## Assignment intake

The intake module imports assignments and calendar commitments, lets students review deadlines, and saves confirmed records for scheduling. See the [setup instructions, sample walkthrough, tests, and team API](intake/README.md).

See the [Person 1 design and upload transcript](intake/DESIGN.md) and [24-bundle evaluation](evaluation/intake/README.md).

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
