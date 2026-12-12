#!/bin/bash
# Run agent-vs-agent matches forever: one hour per match, no tick limit.
# Stop with: kill "$(cat /run/openra-forever.pid)"
set -u

DIR=${JANITOR_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
cd "$DIR" || exit 1

PYTHON=${OPENRA_PYTHON:-$HOME/venv-openra/bin/python}
PIDFILE=${FOREVER_PIDFILE:-/run/openra-forever.pid}
WALL=${MATCH_WALL_SECONDS:-3600}
TICKS=${MATCH_MAX_TICKS:-0}
SLEEP_BETWEEN=${SLEEP_BETWEEN_MATCHES:-10}
START_SEED=${START_SEED:-42}
MIN_DECISIONS=${MIN_DECISIONS:-5}
FAIL_STREAK=${FAIL_STREAK_BEFORE_BACKOFF:-3}
FAIL_BACKOFF=${FAIL_BACKOFF_S:-300}
DATA=${OPENRA_RL_DATA:-$HOME/openra-rl-data}
MATCHES=${MATCHES_DIR:-$DATA/matches}
EPISODES=${EPISODES_DIR:-$DATA/episodes}
mkdir -p "$MATCHES" "$EPISODES"

echo $$ > "$PIDFILE"

# Prefer an explicit key; otherwise read it from the local (git-ignored) config.
if [ -z "${LLM_API_KEY:-}" ]; then
  cfg=${MATCH_CONFIG:-configs/smoke.yaml}
  if [ -f "$cfg" ]; then
    LLM_API_KEY=$("$PYTHON" -c "import sys,yaml;print((yaml.safe_load(open(sys.argv[1]))['players'][0]['llm'].get('api_key') or ''))" "$cfg")
  fi
fi
export LLM_API_KEY

child=""
kill_tree() {
  local p=$1 c
  for c in $(pgrep -P "$p" 2>/dev/null); do kill_tree "$c"; done
  kill -TERM "$p" 2>/dev/null
}
trap 'echo "[supervisor] $(date -Is) stop requested"; [ -n "$child" ] && kill_tree "$child"; rm -f "$PIDFILE"; exit 0' TERM INT

i=0
fails=0
while true; do
  seed=$((START_SEED + i * 137))
  echo "[supervisor] $(date -Is) starting match $i seed=$seed"
  "$PYTHON" -u night_batch.py \
    --games 1 --ticks "$TICKS" --wall "$WALL" \
    --seeds "$seed" --out "$EPISODES" --matches "$MATCHES" &
  child=$!
  wait "$child"
  rc=$?
  child=""
  echo "[supervisor] $(date -Is) match $i finished rc=$rc"

  # Provider aborts leave 9-second shells; archive them and back off when the
  # endpoint is clearly down instead of filling the gallery with noise.
  reaped=$("$PYTHON" "$DIR/reap.py" "$MATCHES" "$EPISODES" "$MIN_DECISIONS")
  echo "[supervisor] $(date -Is) $reaped"
  steps=$(printf '%s' "$reaped" | sed -n 's/.*"steps": \([0-9]*\).*/\1/p')
  if [ "${steps:-0}" -lt "$MIN_DECISIONS" ]; then
    fails=$((fails + 1))
  else
    fails=0
  fi

  i=$((i + 1))
  if [ "$fails" -ge "$FAIL_STREAK" ]; then
    echo "[supervisor] $(date -Is) endpoint unhealthy: $fails low-decision matches, sleeping ${FAIL_BACKOFF}s"
    sleep "$FAIL_BACKOFF"
  else
    sleep "$SLEEP_BETWEEN"
  fi
done
