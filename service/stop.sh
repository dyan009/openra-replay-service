#!/bin/bash
# Stop the OpenRA replay service, its VNC stack, and the current player.
set -u

curl -s -X POST --max-time 2 "http://127.0.0.1:${REPLAY_PORT:-6080}/api/stop" >/dev/null 2>&1 || true

for name in service websockify x11vnc; do
  pidfile="/run/openra-replay-${name}.pid"
  if [ -f "$pidfile" ]; then
    pid=$(cat "$pidfile" 2>/dev/null || true)
    [ -n "${pid:-}" ] && kill "$pid" 2>/dev/null || true
    rm -f "$pidfile"
  fi
done

sleep 1
pkill -x websockify 2>/dev/null || true
pkill -x x11vnc 2>/dev/null || true

# Stop only the replay player, never the multi-session daemon.
for pid in $(ps -eo pid,args | grep '[L]aunch.Replay=' | awk '{print $1}'); do
  kill -TERM "$pid" 2>/dev/null || true
done

# Xvfb is owned by the service only if the pidfile exists.
if [ -f /run/openra-replay-xvfb.pid ]; then
  pid=$(cat /run/openra-replay-xvfb.pid 2>/dev/null || true)
  [ -n "${pid:-}" ] && kill "$pid" 2>/dev/null || true
  rm -f /run/openra-replay-xvfb.pid
fi

echo "replay service stopped"
