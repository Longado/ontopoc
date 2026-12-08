#!/bin/sh
# Checks the public demo: GET <base-url>/ and <base-url>/api/ontology/health. Up means 200 on both and the health
# JSON saying {"ok": true}. A failure is tried again twice, WATCH_RETRY_WAIT seconds apart (30 by default), so one
# blip does not count. Prints a Markdown report for the demo-down issue: the time, both status codes and the first
# 300 bytes of each response (public pages: it sends no credentials and so can quote nothing secret).
# Exit 0 up, 1 down, 2 usage. Read-only GETs; .github/workflows/demo-watch.yml runs it every 30 minutes.
set -u
BASE="${1:-}"
[ -n "$BASE" ] || { echo "usage: watch.sh <base-url>, e.g. https://demo.example.com" >&2; exit 2; }
BASE="${BASE%/}"
HEALTH_PATH=/api/ontology/health
WAIT="${WATCH_RETRY_WAIT:-30}"
TRIES=3
WORK=$(mktemp -d) || exit 2
trap 'rm -rf "$WORK"' EXIT

get() {   # get <url> <name>: the status code (000 when there was no answer) into $WORK/<name>.code, the body into .body
  curl -sS --connect-timeout 5 --max-time 15 -o "$WORK/$2.body" -w '%{http_code}' "$1" \
    > "$WORK/$2.code" 2> "$WORK/$2.err" || true
  [ -s "$WORK/$2.code" ] || echo 000 > "$WORK/$2.code"
  [ -f "$WORK/$2.body" ] || : > "$WORK/$2.body"
}

health_ok() {
  python3 -I -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("ok") is True else 1)' \
    < "$WORK/health.body" 2>/dev/null
}

excerpt() {   # the first 300 bytes, printable ASCII only, with no backticks or tildes to break the fence
  head -c 300 "$WORK/$1.body" | LC_ALL=C tr -c '[:print:]\n' '?' | LC_ALL=C tr '`~' "''"
  if [ -s "$WORK/$1.err" ]; then echo; head -c 300 "$WORK/$1.err" | LC_ALL=C tr -c '[:print:]\n' '?' | LC_ALL=C tr '`~' "''"; fi
}

try=1
while :; do
  get "$BASE/" home
  get "$BASE$HEALTH_PATH" health
  home=$(cat "$WORK/home.code"); health=$(cat "$WORK/health.code")
  ok=no
  [ "$health" = 200 ] && health_ok && ok=yes
  [ "$home" = 200 ] && [ "$ok" = yes ] && break
  echo "try $try: home $home, health $health, health ok: $ok" >&2
  [ "$try" -ge "$TRIES" ] && break
  try=$((try + 1))
  sleep "$WAIT"
done

now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
if [ "$home" = 200 ] && [ "$ok" = yes ]; then
  echo "Demo up at $now: home $home, health $health with ok true (try $try of $TRIES)."
  exit 0
fi

cat <<EOF
**Demo down** at $now (UTC), after $TRIES tries ${WAIT} s apart.

| Check | URL | Status |
|---|---|---|
| Home | $BASE/ | $home |
| Health | $BASE$HEALTH_PATH | $health (ok true: $ok) |

Home, first 300 bytes:

~~~
$(excerpt home)
~~~

Health, first 300 bytes:

~~~
$(excerpt health)
~~~
EOF
exit 1
