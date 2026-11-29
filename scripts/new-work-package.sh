#!/usr/bin/env bash
# Start work on a ticket: create the ticket branch from develop and a tracking file in .work/.
#
# Usage (from the repository root):
#   scripts/new-work-package.sh <issue-number> [short-title]
#
# With the GitHub CLI (gh) installed and logged in, the title is read from the issue.
# Without gh, pass the title yourself.
set -euo pipefail

usage() {
  echo "Usage: scripts/new-work-package.sh <issue-number> [short-title]" >&2
  exit 1
}

[[ $# -ge 1 && $1 =~ ^[0-9]+$ ]] || usage
issue=$1
title=${2:-}

repo_root=$(git rev-parse --show-toplevel)
cd "$repo_root"

template=Documentation/development/work-package-template.md
base=${BASE_BRANCH:-develop}
repo_url=https://github.com/amosproj/amos2026ws01-legacy-migrator

if [[ -z $title ]]; then
  if command -v gh >/dev/null 2>&1; then
    title=$(gh issue view "$issue" --json title --jq .title) || {
      echo "Could not read issue #$issue with gh. Pass the title as the second argument." >&2
      exit 1
    }
  else
    echo "gh is not installed. Pass the title: scripts/new-work-package.sh $issue \"short title\"" >&2
    exit 1
  fi
fi

if [[ -n $(git status --porcelain --untracked-files=no) ]]; then
  echo "You have uncommitted changes. Commit or stash them before starting a new work package." >&2
  exit 1
fi

# Branch name: <issue>-<slug>, e.g. 152-extract-source-lookup-service
slug=$(printf '%s' "$title" \
  | sed -E 's/^[a-z]+(\([^)]*\))?: *//' \
  | tr '[:upper:]' '[:lower:]' \
  | sed -E 's/[^a-z0-9]+/-/g; s/^-+//; s/-+$//' \
  | cut -c1-50 \
  | sed -E 's/-+$//')
branch="$issue-$slug"
work_file=".work/$branch.md"

git fetch origin "$base"
base_sha=$(git rev-parse --short "origin/$base")

if git show-ref --verify --quiet "refs/heads/$branch"; then
  echo "Branch $branch already exists. Check it out and read $work_file instead." >&2
  exit 1
fi
# --no-track so a later push goes to origin/<branch>, not to the base branch.
git switch --no-track -c "$branch" "origin/$base"

mkdir -p .work
# Escape characters that sed would treat specially in the replacement.
escape() { printf '%s' "$1" | sed -e 's/[\/&|]/\\&/g'; }
sed -e "s|{{ISSUE}}|$issue|g" \
    -e "s|{{TITLE}}|$(escape "$title")|g" \
    -e "s|{{ISSUE_URL}}|$repo_url/issues/$issue|g" \
    -e "s|{{BRANCH}}|$branch|g" \
    -e "s|{{BASE}}|$base@$base_sha|g" \
    "$template" > "$work_file"

git add "$work_file"
git commit -s -q -m "chore: start work package #$issue"

echo "Created branch $branch and $work_file."
echo "Next: start your agent and tell it to read $work_file and issue #$issue."
