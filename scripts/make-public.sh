#!/usr/bin/env bash
# Make the repository public and turn on the protections that are free for
# public repositories. Run once, as an organization owner, after the team has
# agreed to go public (see the "Make the repository public" issue).
#
# Usage:
#   scripts/make-public.sh [--dry-run] [OWNER/REPO]
#
# Steps (each is idempotent, so the script is safe to re-run):
#   1. Change visibility to public (asks you to type the repo name first).
#   2. Enable secret scanning and push protection, Dependabot alerts and
#      security updates, private vulnerability reporting, and automatic
#      deletion of merged branches.
#   3. Create or update the "main" ruleset from .github/rulesets/main.json:
#      changes to main go through pull requests whose CI, CodeQL and
#      dependency-review checks pass; force-pushes and deletion are blocked;
#      organization admins can bypass in an emergency.
#
# Requires: gh (authenticated as an org owner / repo admin).

set -euo pipefail

DEFAULT_REPO="deadlinerescueorg/Deadline_Rescue_COMSW4995"
RULESET_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.github/rulesets/main.json"
RULESET_NAME="main" # must match "name" in the ruleset file
DRY_RUN=0

usage() {
  sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    -h | --help) usage; exit 0 ;;
    -*) echo "Unknown option: $1" >&2; exit 2 ;;
    *) REPO="$1" ;;
  esac
  shift
done
REPO="${REPO:-$DEFAULT_REPO}"

# Run a command, or only print it in --dry-run mode.
run() {
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

step() { printf '\n==> %s\n' "$1"; }

# --- Preflight -------------------------------------------------------------
command -v gh >/dev/null || { echo "gh (GitHub CLI) is required." >&2; exit 1; }
[[ -f "$RULESET_FILE" ]] || { echo "Missing $RULESET_FILE" >&2; exit 1; }
grep -q "\"name\": \"$RULESET_NAME\"" "$RULESET_FILE" ||
  { echo "$RULESET_FILE must be named '$RULESET_NAME'." >&2; exit 1; }

if [[ "$(gh api "repos/$REPO" --jq '.permissions.admin')" != "true" ]]; then
  echo "You need admin access to $REPO (organization owner)." >&2
  exit 1
fi
visibility="$(gh api "repos/$REPO" --jq '.visibility')"
echo "Repository: $REPO (currently $visibility)"

# --- 1. Visibility -----------------------------------------------------------
step "1/3 Visibility"
if [[ "$visibility" == "public" ]]; then
  echo "Already public."
else
  cat <<EOF
Making $REPO public means anyone can read its code and full history.
Forks and clones made while it is public cannot be recalled later.
EOF
  if [[ $DRY_RUN -eq 0 ]]; then
    read -r -p "Type '$REPO' to confirm: " answer
    [[ "$answer" == "$REPO" ]] || { echo "Confirmation did not match; nothing changed." >&2; exit 1; }
  fi
  run gh repo edit "$REPO" --visibility public --accept-visibility-change-consequences
fi

# --- 2. Security features and housekeeping -----------------------------------
step "2/3 Security features"
run gh api --silent -X PATCH "repos/$REPO" --input - <<'EOF'
{
  "delete_branch_on_merge": true,
  "security_and_analysis": {
    "secret_scanning": { "status": "enabled" },
    "secret_scanning_push_protection": { "status": "enabled" }
  }
}
EOF
run gh api --silent -X PUT "repos/$REPO/vulnerability-alerts"
run gh api --silent -X PUT "repos/$REPO/automated-security-fixes"
run gh api --silent -X PUT "repos/$REPO/private-vulnerability-reporting"
if [[ $DRY_RUN -eq 0 ]]; then
  echo "Secret scanning + push protection, Dependabot alerts + security updates,"
  echo "private vulnerability reporting and branch auto-deletion are enabled."
fi

# --- 3. Ruleset for main -----------------------------------------------------
step "3/3 Ruleset for main"
# Private Free-plan repos cannot list rulesets, so only look once public.
existing_id=""
if [[ "$visibility" == "public" || $DRY_RUN -eq 0 ]]; then
  existing_id="$(gh api "repos/$REPO/rulesets" \
    --jq ".[] | select(.name == \"$RULESET_NAME\") | .id")"
fi
if [[ -n "$existing_id" ]]; then
  run gh api --silent -X PUT "repos/$REPO/rulesets/$existing_id" --input "$RULESET_FILE"
  [[ $DRY_RUN -eq 1 ]] || echo "Updated ruleset '$RULESET_NAME' (id $existing_id)."
else
  run gh api --silent -X POST "repos/$REPO/rulesets" --input "$RULESET_FILE"
  [[ $DRY_RUN -eq 1 ]] || echo "Created ruleset '$RULESET_NAME'."
fi

if [[ $DRY_RUN -eq 1 ]]; then
  echo; echo "Dry run complete: nothing was changed."; exit 0
fi

cat <<EOF

Done. Next:
  - Re-run the checks on any open pull request (or click "Update branch") so the
    new CodeQL and dependency-review checks report; they are now required.
  - Review settings: https://github.com/$REPO/settings/rules
EOF
