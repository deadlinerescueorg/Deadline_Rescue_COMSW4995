# Contributing

Setup, the checks CI runs, and how changes reach `main`. For running the app, see the [README](README.md).

## Checks

CI (`.github/workflows/ci.yml`) runs on every push to `main` and every pull
request. It runs these jobs:

- lint and strict type checking;
- tests on Python 3.11 to 3.14;
- the three evaluations, compared against the committed results;
- the UI's lint, tests and build.

Run the same checks locally before pushing:

```sh
uv venv && source .venv/bin/activate      # or: python -m venv .venv
uv pip install -r requirements.lock       # or: python -m pip install -r requirements.lock
npm ci --prefix ui                 # UI packages (also used by the UI pre-commit hooks)
pre-commit install                        # every linter below runs on each commit
pre-commit run --all-files                # run them all now (CI does this)

ruff check . && ruff format --check .     # Python lint and format
mypy                                      # strict type checking
pytest --cov                              # tests, fails below 96% coverage

# Evaluations: rerun each and diff against the committed results, as CI does
python -m evaluation.intake.run > /tmp/intake.json
python -m scripts.compare_results evaluation/intake/results.json /tmp/intake.json
python -m evaluation.scheduling --output /tmp/scheduling.json
python -m scripts.compare_results evaluation/scheduling/results.json /tmp/scheduling.json
python -m evaluation.agent --output /tmp/agent.json
python -m scripts.compare_results evaluation/agent/results.json /tmp/agent.json

cd ui
npm run lint && npm run format:check      # ESLint (incl. JSX accessibility) and Prettier
npm test && npm run build                 # Vitest and the production build
cd ..                                     # back to the repository root
```

## Linters

The pre-commit hooks (`.pre-commit-config.yaml`) are the linters. CI runs them in the "Lint & type-check (Python)" job; the UI job runs ESLint and Prettier itself.

| Linter | Checks | Settings |
| --- | --- | --- |
| [ruff](https://docs.astral.sh/ruff/) | Python lint (38 rule families, including security, docstrings, annotations and pytest style) and formatting | `pyproject.toml` |
| [mypy](https://mypy.readthedocs.io/) `--strict` | Python types (run separately, not a hook) | `pyproject.toml` |
| [ESLint](https://eslint.org/) + [jsx-a11y-x](https://github.com/es-tooling/eslint-plugin-jsx-a11y-x) | UI JavaScript, React Hooks and strict JSX accessibility rules | `ui/eslint.config.js` |
| [Prettier](https://prettier.io/) | UI formatting | `ui/.prettierrc.json` |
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

## Regenerating the lock

After changing any `requirements*.txt` range, regenerate the lock. CI
re-resolves the ranges and fails when the pinned versions differ: a range that
excludes a locked version, or a package added or removed.

```sh
uv pip compile requirements-dev.txt -o requirements.lock --python-version 3.11 --universal --generate-hashes
```

`.github/workflows/audit.yml` audits the pinned lock, the Python runtime
requirements and all npm packages weekly. Dependabot opens grouped update PRs
every Monday. It updates only the ranged `requirements*.txt` files, so **a
Dependabot Python PR fails CI until the lock is regenerated**: check out its
branch, run the command above, and push the updated `requirements.lock` to it.
CodeRabbit reviews pull requests once its GitHub App is installed (settings in
`.coderabbit.yaml`).

## Merging and security checks

Once the repository is public and `scripts/make-public.sh` has run, changes reach `main` only through pull requests. Two rulesets in `.github/rulesets/` decide when a pull request can merge:

- `main.json` requires 11 checks to pass. Those are the CI jobs (lint and type check, tests on Python 3.11–3.14, the evaluations matching their committed results, the UI build), CodeQL analysis of Python, JavaScript and the workflows (`codeql.yml`), and dependency review (`dependency-review.yml`). Dependency review fails when a pull request adds a dependency with a known high-severity vulnerability.
- `code-scanning.json` blocks pull requests that introduce new high-severity CodeQL alerts. A passing CodeQL check only means the scan ran, so this rule is what stops a merge on its findings.

Organization admins can bypass both rules on a pull request in an emergency. Nobody can push to `main` directly. The required checks match workflow jobs by name, so rename a job only together with the ruleset; the `required-checks` pre-commit hook catches mismatches. OpenSSF Scorecard (`scorecard.yml`) grades the repository's supply-chain practices weekly. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
