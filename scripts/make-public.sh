#!/usr/bin/env bash
# Make the repository public and turn on the protections that are free for
# public repositories. Run as an organization owner after the team has agreed
# to go public (see the "Make the repository public" issue).
#
# Usage:
#   scripts/make-public.sh [--dry-run] [OWNER/REPO]
#
# Steps (each is idempotent, so the script is safe to re-run):
#   1. Change visibility to public (asks you to type the repo name first).
#   2. Enable secret scanning and push protection, Dependabot alerts and
#      security updates, private vulnerability reporting, auto-merge and
#      automatic deletion of merged branches.
#   3. Create or update the "main" ruleset (.github/rulesets/main.json):
#      changes to main go through pull requests whose CI, CodeQL and
#      dependency-review checks pass; force-pushes and deletion are blocked;
#      organization admins can bypass on pull requests in an emergency.
#   4. Create or update the "code-scanning" ruleset, which blocks merges that
#      add high-severity CodeQL alerts. GitHub only enforces it once main has
#      CodeQL results, so this step waits until the CodeQL workflow has run on
#      main; re-run the script after merging the PR that adds it.
#
# Requires: gh (authenticated as an org owner / repo admin).

set -euo pipefail

DEFAULT_REPO="deadlinerescueorg/Deadline_Rescue_COMSW4995"
RULESET_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.github/rulesets"
DRY_RUN=0

usage() {
  sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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

# Create the ruleset named $2 from file $1, or update it if it already exists.
apply_ruleset() {
  local file="$1" name="$2" existing_id=""
  grep -q "\"name\": \"$name\"" "$file" ||
    { echo "$file must be named '$name'." >&2; exit 1; }
  # Private Free-plan repos cannot list rulesets, so only look once public.
  if [[ "$visibility" == "public" || $DRY_RUN -eq 0 ]]; then
    existing_id="$(gh api "repos/$REPO/rulesets?includes_parents=false" \
      --jq ".[] | select(.name == \"$name\") | .id")"
  fi
  if [[ -n "$existing_id" ]]; then
    run gh api --silent -X PUT "repos/$REPO/rulesets/$existing_id" --input "$file"
    [[ $DRY_RUN -eq 1 ]] || echo "Updated ruleset '$name' (id $existing_id)."
  else
    run gh api --silent -X POST "repos/$REPO/rulesets" --input "$file"
    [[ $DRY_RUN -eq 1 ]] || echo "Created ruleset '$name'."
  fi
}

# --- Preflight -------------------------------------------------------------
command -v gh >/dev/null || { echo "gh (GitHub CLI) is required." >&2; exit 1; }
for f in main code-scanning; do
  [[ -f "$RULESET_DIR/$f.json" ]] || { echo "Missing $RULESET_DIR/$f.json" >&2; exit 1; }
done

if [[ "$(gh api "repos/$REPO" --jq '.permissions.admin')" != "true" ]]; then
  echo "You need admin access to $REPO (organization owner)." >&2
  exit 1
fi
visibility="$(gh api "repos/$REPO" --jq '.visibility')"
echo "Repository: $REPO (currently $visibility)"

# --- 1. Visibility -----------------------------------------------------------
step "1/4 Visibility"
if [[ "$visibility" == "public" ]]; then
  echo "Already public."
else
  cat <<EOF
Making $REPO public means anyone can read its code and full history.
Forks and clones made while it is public cannot be recalled later.
EOF
  if [[ $DRY_RUN -eq 0 ]]; then
    [[ -t 0 ]] || { echo "Run this script in an interactive terminal to confirm." >&2; exit 1; }
    read -r -p "Type '$REPO' to confirm: " answer
    [[ "$answer" == "$REPO" ]] || { echo "Confirmation did not match; nothing changed." >&2; exit 1; }
  fi
  run gh repo edit "$REPO" --visibility public --accept-visibility-change-consequences
fi

# --- 2. Security features and housekeeping -----------------------------------
step "2/4 Security features"
run gh api --silent -X PATCH "repos/$REPO" --input - <<'EOF'
{
  "allow_auto_merge": true,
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
  echo "private vulnerability reporting, auto-merge and branch auto-deletion are on."
fi

# --- 3. Required checks on main ---------------------------------------------
step "3/4 Ruleset 'main' (required checks)"
apply_ruleset "$RULESET_DIR/main.json" main

# --- 4. Code scanning gate ---------------------------------------------------
step "4/4 Ruleset 'code-scanning' (block new high-severity CodeQL alerts)"
analyses=0
if [[ "$visibility" == "public" || $DRY_RUN -eq 0 ]]; then
  # gh prints the error body to stdout on failure, so keep output only on success.
  if out="$(gh api "repos/$REPO/code-scanning/analyses?ref=refs/heads/main&tool_name=CodeQL&per_page=1" \
    --jq 'length' 2>/dev/null)" && [[ "$out" =~ ^[0-9]+$ ]]; then
    analyses="$out"
  fi
fi
if [[ "$analyses" -gt 0 ]]; then
  apply_ruleset "$RULESET_DIR/code-scanning.json" code-scanning
  code_scanning_done=1
else
  echo "Skipped: main has no CodeQL results yet, and GitHub would block every"
  echo "merge until it does. Merge the PR that adds codeql.yml, wait for the"
  echo "CodeQL run on main to finish, then re-run this script."
  code_scanning_done=0
fi

if [[ $DRY_RUN -eq 1 ]]; then
  echo; echo "Dry run complete: nothing was changed."; exit 0
fi

echo
echo "Done. Next:"
if [[ $code_scanning_done -eq 0 ]]; then
  cat <<EOF
  - Re-run the failed CodeQL and Dependency review workflows on the PR that
    adds them, then merge it.
  - On other open pull requests click "Update branch" so the new required
    checks run (until then they can only be merged by an organization owner).
  - After CodeQL finishes on main, re-run this script to enable step 4.
EOF
fi
echo "  - Review settings: https://github.com/$REPO/settings/rules"
