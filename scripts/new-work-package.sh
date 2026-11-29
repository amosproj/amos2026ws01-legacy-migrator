#!/usr/bin/env bash
# Start work on a ticket: create the ticket branch from develop and a tracking file in .work/.
#
# Usage (from anywhere inside the repository):
#   scripts/new-work-package.sh <issue-number> "<issue title>"
#
# Afterwards, open the tracking file and paste the issue description and the
# "Refactoring work package" comment into its "Ticket" section.
#
# Optional: with the GitHub CLI (gh) installed and logged in, you can leave out
# the title. The script then reads the title, description and work package
# comment from GitHub and fills in the "Ticket" section for you.
set -euo pipefail

usage() {
  echo "Usage: scripts/new-work-package.sh <issue-number> \"<issue title>\"" >&2
  exit 1
}

[[ $# -ge 1 && $1 =~ ^[0-9]+$ ]] || usage
issue=$1
title=${2:-}

repo_root=$(git rev-parse --show-toplevel)
cd "$repo_root"

template=Documentation/development/tracking-file-template.md
base=${BASE_BRANCH:-develop}
repo_url=https://github.com/amosproj/amos2026ws01-legacy-migrator
issue_url="$repo_url/issues/$issue"

use_gh=false
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  use_gh=true
fi

if [[ -z $title ]]; then
  if ! $use_gh; then
    echo "Pass the issue title as the second argument:" >&2
    echo "  scripts/new-work-package.sh $issue \"<title from $issue_url>\"" >&2
    exit 1
  fi
  title=$(gh issue view "$issue" --json title --jq .title) || {
    echo "Could not read issue #$issue with gh. Pass the title as the second argument." >&2
    exit 1
  }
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

if git show-ref --verify --quiet "refs/heads/$branch"; then
  echo "Branch $branch already exists. Check it out and read $work_file instead." >&2
  exit 1
fi

git fetch origin "$base"
base_sha=$(git rev-parse --short "origin/$base")

# Content for the "Ticket" section: copied from GitHub with gh, otherwise a paste reminder.
ticket_file=$(mktemp)
trap 'rm -f "$ticket_file"' EXIT
ticket_filled=false
if $use_gh; then
  description=$(gh issue view "$issue" --json body --jq .body) || description=
  comment=$(gh issue view "$issue" --json comments --jq \
    '[.comments[] | select(.body | startswith("## Refactoring work package")) | .body] | last // ""') || comment=
  if [[ -n $comment ]]; then
    # Nest headings below "## Ticket": description headings go under "### Issue description",
    # the comment's own "## Refactoring work package" becomes "###".
    # Lines inside ``` fences (for example shell comments) are left alone.
    demote() {
      awk -v add="$1" '
        /^```/ { fenced = !fenced }
        !fenced && /^#{1,5} / { $0 = add $0 }
        { print }
      '
    }
    {
      printf '### Issue description\n\n'
      printf '%s\n\n' "$description" | demote '##'
      printf '%s\n' "$comment" | demote '#'
    } > "$ticket_file"
    ticket_filled=true
  else
    echo "Could not find a \"## Refactoring work package\" comment on #$issue. Paste the ticket by hand." >&2
  fi
fi
if ! $ticket_filled; then
  cat > "$ticket_file" <<EOF
<!-- Paste the issue description and the "Refactoring work package" comment from
$issue_url below, then delete this comment. -->

### Issue description

### Refactoring work package
EOF
fi

# --no-track so a later push goes to origin/<branch>, not to the base branch.
git switch --no-track -c "$branch" "origin/$base"

mkdir -p .work
# Escape characters that sed would treat specially in the replacement.
escape() { printf '%s' "$1" | sed -e 's/[\/&|]/\\&/g'; }
sed -e "s|{{ISSUE}}|$issue|g" \
    -e "s|{{TITLE}}|$(escape "$title")|g" \
    -e "s|{{ISSUE_URL}}|$issue_url|g" \
    -e "s|{{BRANCH}}|$branch|g" \
    -e "s|{{BASE}}|$base@$base_sha|g" \
    "$template" \
  | awk -v ticket="$ticket_file" '
      $0 == "{{TICKET}}" { while ((getline line < ticket) > 0) print line; next }
      { print }
    ' > "$work_file"

git add "$work_file"
git commit -s -q -m "chore: start work package #$issue"

echo "Created branch $branch and $work_file."
if $ticket_filled; then
  echo "The Ticket section was filled from GitHub."
else
  echo "Next: open $work_file and paste the issue description and work package comment from"
  echo "  $issue_url"
  echo "into the Ticket section, then commit it."
fi
echo "Then start your agent and tell it to read $work_file."
