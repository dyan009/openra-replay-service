#!/usr/bin/env bash
# Start Xvfb + the OpenRA-RL server (headless Null platform) and wait for health.
set -euo pipefail

OPENRA_RL_DIR="${OPENRA_RL_DIR:-$HOME/openra-rl}"
VENV="${VENV:-$HOME/venv-openra}"
PORT="${PORT:-8000}"

pgrep -f '[X]vfb :99' >/dev/null || {
  echo "starting Xvfb :99"
  setsid Xvfb :99 -screen 0 1024x768x24 -ac +extension GLX +render -noreset \
    </dev/null >/tmp/xvfb.log 2>&1 &
  sleep 2
}

if curl -sf -m 2 "http://localhost:$PORT/health" >/dev/null 2>&1; then
  echo "server already healthy on :$PORT"
  exit 0
fi

cd "$OPENRA_RL_DIR"
setsid env \
  OPENRA_PATH="$OPENRA_RL_DIR/OpenRA" \
  DISPLAY=:99 LIBGL_ALWAYS_SOFTWARE=1 MESA_GL_VERSION_OVERRIDE=3.3 \
  AI_SLOT=Multi0 BOT_TYPE="${BOT_TYPE:-beginner}" RECORD_REPLAYS=true PYTHONUNBUFFERED=1 \
  "$VENV/bin/python" -m openra_env.server.app \
  </dev/null >/tmp/openra-server.log 2>&1 &

echo -n "waiting for :$PORT"
for _ in $(seq 1 60); do
  if curl -sf -m 2 "http://localhost:$PORT/health" >/dev/null 2>&1; then
    echo " -> healthy"
    exit 0
  fi
  echo -n "."
  sleep 2
done
echo " -> FAILED (see /tmp/openra-server.log)"
exit 1
