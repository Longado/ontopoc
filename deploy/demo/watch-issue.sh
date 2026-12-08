#!/bin/sh
# watch-issue.sh <watch.sh exit code> <report file>: keeps one GitHub issue labelled demo-down, with gh (GH_TOKEN and
# GH_REPO from the workflow). Down with none open: opens it. Down with one open: comments only when the last comment,
# or the opening if it has none, is WATCH_COMMENT_HOURS (6) or more hours old, so a long outage does not notify every
# 30 minutes. Up with one open: comments "Back up" with the time and closes it. Up with none open: nothing.
set -eu
CODE="$1"
REPORT="$2"
HOURS="${WATCH_COMMENT_HOURS:-6}"
open=$(gh issue list --label demo-down --state open --limit 1 --json number --jq '.[0].number // empty')

if [ "$CODE" = 1 ]; then
  if [ -z "$open" ]; then
    gh label create demo-down --color B60205 --description "The public demo failed its scheduled check" 2>/dev/null || true
    gh issue create --title "Demo down" --label demo-down --body-file "$REPORT"
    exit 0
  fi
  last=$(gh issue view "$open" --json createdAt,comments --jq '([.createdAt] + [.comments[].createdAt]) | max')
  if python3 -I -c 'import sys; from datetime import datetime, timezone
last = datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00"))
sys.exit(0 if (datetime.now(timezone.utc) - last).total_seconds() >= float(sys.argv[2]) * 3600 else 1)' "$last" "$HOURS"; then
    gh issue comment "$open" --body-file "$REPORT"
  else
    echo "Still down; issue #$open was last updated at $last, under $HOURS hours ago: no comment this time."
  fi
elif [ -n "$open" ]; then
  up=$(mktemp)
  trap 'rm -f "$up"' EXIT
  printf 'Back up at %s (UTC).\n\n%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(cat "$REPORT")" > "$up"
  gh issue comment "$open" --body-file "$up"
  gh issue close "$open"
fi
