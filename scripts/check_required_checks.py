"""Verify that every required status check in .github/rulesets/ can report.

The "main" ruleset requires checks by their exact names, such as
``Tests (Python 3.11)``. If a workflow job is renamed, or a value is dropped
from its matrix, that check never reports again and every pull request waits
for it forever. This script expands each workflow's job names (substituting
``${{ matrix.<key> }}`` with the matrix values) and fails when a required
check has no job that produces it on ``pull_request`` events.

Run from the repository root (pre-commit does this):
    python scripts/check_required_checks.py
"""

from __future__ import annotations

import itertools
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
RULESETS = ROOT / ".github" / "rulesets"
WORKFLOWS = ROOT / ".github" / "workflows"
MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.([A-Za-z0-9_-]+)\s*\}\}")


def required_checks() -> dict[str, str]:
    """Map each required check name to the ruleset file that requires it."""
    found: dict[str, str] = {}
    for path in sorted(RULESETS.glob("*.json")):
        ruleset = json.loads(path.read_text())
        for rule in ruleset.get("rules", []):
            if rule.get("type") != "required_status_checks":
                continue
            for check in rule["parameters"]["required_status_checks"]:
                found[check["context"]] = path.name
    return found


def triggers(workflow: dict[Any, Any]) -> set[str]:
    """Return the event names a workflow runs on."""
    # PyYAML (YAML 1.1) parses the bare key ``on`` as the boolean True.
    on = workflow.get("on", workflow.get(True, {}))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on or {})


def job_names(job_id: str, job: dict[str, Any]) -> set[str]:
    """Expand a job's display name for every combination of matrix values."""
    name = str(job.get("name", job_id))
    keys = MATRIX_REF.findall(name)
    if not keys:
        return {name}
    matrix = job.get("strategy", {}).get("matrix", {})
    values = [[str(v) for v in matrix.get(key, [])] for key in keys]
    names = set()
    for combo in itertools.product(*values):
        expanded = name
        for key, value in zip(keys, combo, strict=True):
            expanded = re.sub(
                r"\$\{\{\s*matrix\." + re.escape(key) + r"\s*\}\}", value, expanded
            )
        names.add(expanded)
    return names


def pull_request_checks() -> set[str]:
    """Return every check name produced by workflows that run on pull requests."""
    names: set[str] = set()
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text())
        if "pull_request" not in triggers(workflow):
            continue
        for job_id, job in workflow.get("jobs", {}).items():
            names |= job_names(job_id, job)
    return names


def main() -> int:
    """Report required checks that no pull-request job produces."""
    produced = pull_request_checks()
    missing = {
        check: source
        for check, source in required_checks().items()
        if check not in produced
    }
    for check, source in sorted(missing.items()):
        print(
            f"{source}: required check {check!r} is not produced by any job "
            "that runs on pull_request. Rename the job back, or update the "
            "ruleset and re-run scripts/make-public.sh.",
            file=sys.stderr,
        )
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
