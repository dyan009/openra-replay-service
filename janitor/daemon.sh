#!/usr/bin/env bash
# Start the headless OpenRA multi-session daemon on :9999 (agent-vs-agent matches).
set -euo pipefail

OPENRA_RL_DIR="${OPENRA_RL_DIR:-$HOME/openra-rl}"
PORT="${GRPC_PORT:-9999}"

cd "$OPENRA_RL_DIR/OpenRA"
if pgrep -f "Launch.MultiSession=$PORT" >/dev/null; then
  echo "daemon already running on :$PORT"
  exit 0
fi

setsid env DOTNET_ROLL_FORWARD=LatestMajor \
  OPENRA_PATH="$OPENRA_RL_DIR/OpenRA" \
  dotnet bin/OpenRA.dll \
    "Engine.EngineDir=$OPENRA_RL_DIR/OpenRA" \
    Game.Mod=ra "Launch.MultiSession=$PORT" Game.Platform=Null Server.RecordReplays=True \
  </dev/null >/tmp/openra-daemon.log 2>&1 &

echo -n "waiting for daemon :$PORT"
for _ in $(seq 1 60); do
  if grep -q "gRPC server started" /tmp/openra-daemon.log 2>/dev/null; then
    echo " -> ready"
    exit 0
  fi
  echo -n "."
  sleep 1
done
echo " -> FAILED (see /tmp/openra-daemon.log)"
exit 1
