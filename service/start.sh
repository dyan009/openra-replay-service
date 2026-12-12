#!/bin/bash
# Start the OpenRA replay service: Xvfb + x11vnc + websockify + gallery.
set -euo pipefail

DIR=${REPLAY_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
LOG=${REPLAY_LOG:-/var/log/openra-replay-service.log}
DISPLAY=${REPLAY_DISPLAY:-:102}
SCREEN=${REPLAY_SCREEN:-1280x960x24}
HTTP_PORT=${REPLAY_PORT:-6080}
VIEWER_PORT=${VIEWER_PORT:-6081}
VNC_PORT=${VNC_PORT:-5900}
mkdir -p /run /var/log

"$DIR/stop.sh" >/dev/null 2>&1 || true
sleep 1

# Dedicated X display.
DISP_NUM=${DISPLAY#:}
if [ ! -S "/tmp/.X11-unix/X$DISP_NUM" ]; then
  setsid nohup Xvfb "$DISPLAY" -screen 0 "$SCREEN" -nolisten tcp \
    >/var/log/openra-replay-xvfb.log 2>&1 </dev/null &
  echo $! > /run/openra-replay-xvfb.pid
  for _ in $(seq 1 30); do
    [ -S "/tmp/.X11-unix/X$DISP_NUM" ] && break
    sleep 0.2
  done
fi

# VNC server, localhost only.
setsid nohup x11vnc -display "$DISPLAY" -forever -shared -nopw -rfbport "$VNC_PORT" -localhost -quiet -desktop "OpenRA replay" \
  >/var/log/openra-replay-x11vnc.log 2>&1 </dev/null &
echo $! > /run/openra-replay-x11vnc.pid

# noVNC web + WebSocket proxy, public on the viewer port.
if [ -f "$DIR/replay_mobile.html" ]; then
  cp "$DIR/replay_mobile.html" /usr/share/novnc/replay_mobile.html
fi
setsid nohup websockify --web=/usr/share/novnc "$VIEWER_PORT" "127.0.0.1:$VNC_PORT" \
  >/var/log/openra-replay-websockify.log 2>&1 </dev/null &
echo $! > /run/openra-replay-websockify.pid

# Gallery + control API, public on the HTTP port.
setsid nohup /usr/bin/python3 -u "$DIR/server.py" >>"$LOG" 2>&1 </dev/null &
echo $! > /run/openra-replay-service.pid

for _ in $(seq 1 40); do
  if curl -sf --max-time 1 "http://127.0.0.1:$HTTP_PORT/healthz" >/dev/null 2>&1; then
    echo "replay service ready"
    echo "  gallery:  http://127.0.0.1:$HTTP_PORT/"
    echo "  viewer:   http://127.0.0.1:$VIEWER_PORT/replay_mobile.html?scale=true"
    exit 0
  fi
  sleep 0.25
done

echo "replay service failed to start; see $LOG" >&2
exit 1
