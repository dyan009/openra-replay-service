#!/usr/bin/env python3
"""OpenRA agent-vs-agent replay service.

Serves a gallery on :6080 and controls a native OpenRA replay player on
DISPLAY :102. The actual VNC view is served by websockify on :6081.
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(os.environ.get("REPLAY_ROOT", Path(__file__).resolve().parent))
OPENRA = Path(os.environ.get("OPENRA_DIR", Path.home() / "openra-rl" / "OpenRA"))
DATA_DIR = Path(os.environ.get("OPENRA_RL_DATA", Path.home() / "openra-rl-data"))
MATCHES = Path(os.environ.get("MATCHES_DIR", DATA_DIR / "matches"))
EPISODES = Path(os.environ.get("EPISODES_DIR", DATA_DIR / "episodes"))
DISPLAY = os.environ.get("REPLAY_DISPLAY", ":102")
HTTP_PORT = int(os.environ.get("REPLAY_PORT", "6080"))
VIEWER_PORT = int(os.environ.get("VIEWER_PORT", "6081"))
PLAYER_LOG = Path(os.environ.get("PLAYER_LOG", "/var/log/openra-replay-player.log"))
MATCH_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def human_duration(seconds) -> str:
    try:
        seconds = int(round(float(seconds)))
    except Exception:
        return "—"
    if seconds < 60:
        return f"{seconds}s"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"


def list_replays() -> list[dict]:
    out = []
    if not MATCHES.is_dir():
        return out
    for d in MATCHES.iterdir():
        if not d.is_dir() or not MATCH_ID_RE.match(d.name):
            continue
        replay = d / "game.orarep"
        match_file = d / "match.json"
        if not replay.is_file() or not match_file.is_file():
            continue
        match = load_json(match_file)
        if not match or not match.get("ended_utc"):
            continue
        ep = load_json(EPISODES / f"m6-{d.name}.json")
        players = ep.get("players") or match.get("players") or []
        names = [p.get("name") or p.get("id") or "?" for p in players]
        result = ep.get("result") or match.get("end_reason") or "unknown"
        out.append({
            "id": d.name,
            "started_utc": match.get("started_utc") or ep.get("started_at") or "",
            "ended_utc": match.get("ended_utc") or "",
            "seed": ep.get("seed", match.get("requested_seed", "")),
            "map": ep.get("map", match.get("map", "")),
            "result": result,
            "winner": match.get("winner") or ep.get("winner") or "",
            "technical": bool(match.get("technical_failure")),
            "tick": match.get("tick", ep.get("ticks", 0)),
            "duration_s": ep.get("duration_s"),
            "players": names,
            "replay_bytes": replay.stat().st_size,
            "mtime": replay.stat().st_mtime,
        })
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out


def read_jsonl(path: Path, limit: int = 5000) -> list[dict]:
    rows = []
    try:
        with path.open() as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
                if len(rows) >= limit:
                    break
    except OSError:
        pass
    return rows


SENSITIVE_KEYS = {"api_key", "apikey", "token", "access_token", "secret", "password", "authorization"}


def sanitize(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            lk = str(k).lower()
            if lk in SENSITIVE_KEYS or lk.endswith(("_api_key", "_secret", "_password")):
                out[k] = "***"
            else:
                out[k] = sanitize(v)
        return out
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


def replay_detail(match_id: str) -> dict:
    if not MATCH_ID_RE.match(match_id):
        raise KeyError("invalid match id")
    run_dir = (MATCHES / match_id).resolve()
    if MATCHES.resolve() not in run_dir.parents:
        raise KeyError("match not found")
    match = load_json(run_dir / "match.json")
    if not match:
        raise KeyError("match metadata missing")
    config = sanitize(load_json(run_dir / "config.json"))
    episode = load_json(EPISODES / f"m6-{match_id}.json")
    config_players = {
        p.get("player_id"): p for p in (config.get("players") or []) if isinstance(p, dict)
    }
    episode_players = {
        p.get("id"): p for p in (episode.get("players") or []) if isinstance(p, dict)
    }

    players = []
    for mp in match.get("players") or []:
        pid = mp.get("player_id") or "?"
        cp = config_players.get(pid, {})
        llm = cp.get("llm") or {}
        ep = episode_players.get(pid, {})
        final = load_json(run_dir / "players" / f"{pid}.final.json")
        raw_steps = read_jsonl(run_dir / "players" / f"{pid}.steps.jsonl")
        steps = []
        for s in raw_steps:
            obs = s.get("obs_summary") or {}
            mil = obs.get("military") or {}
            cmds = []
            for c in (s.get("commands") or [])[:12]:
                cmd = {
                    "action": c.get("action"),
                    "actor_id": c.get("actor_id"),
                    "item_type": c.get("item_type"),
                }
                if c.get("target_x") is not None or c.get("target_y") is not None:
                    cmd["target"] = [c.get("target_x"), c.get("target_y")]
                if c.get("ticks"):
                    cmd["ticks"] = c.get("ticks")
                cmds.append(cmd)
            steps.append({
                "decision": s.get("decision"),
                "obs_tick": s.get("obs_tick"),
                "ack_tick": s.get("ack_tick"),
                "decide_s": s.get("decide_s"),
                "submit_s": s.get("submit_s"),
                "accepted": bool(s.get("accepted")),
                "reason": s.get("reason"),
                "commands": cmds,
                "cash": obs.get("cash"),
                "units": obs.get("units"),
                "buildings": obs.get("buildings"),
                "visible_enemies": obs.get("visible_enemies"),
                "killed": mil.get("units_killed"),
                "lost": mil.get("units_lost"),
                "injected": (s.get("policy") or {}).get("injected_commands"),
            })

        decides = [s["decide_s"] for s in steps if isinstance(s.get("decide_s"), (int, float))]
        final_stats = {
            "cash": (final.get("economy") or {}).get("cash"),
            "units": len(final.get("units") or []),
            "buildings": len(final.get("buildings") or []),
            "killed": (final.get("military") or {}).get("units_killed"),
            "lost": (final.get("military") or {}).get("units_lost"),
            "army_value": (final.get("military") or {}).get("army_value"),
            "explored": final.get("explored_percent"),
        }
        players.append({
            "player_id": pid,
            "name": mp.get("name") or cp.get("name") or pid,
            "kind": mp.get("kind") or cp.get("kind"),
            "model": mp.get("model") or llm.get("model"),
            "profile": mp.get("profile") or llm.get("profile"),
            "faction": mp.get("faction"),
            "llm": llm,
            "script": cp.get("script") or {},
            "decisions": ep.get("decisions", len(steps)),
            "accepted": ep.get("accepted", sum(1 for s in steps if s["accepted"])),
            "avg_decide_s": ep.get("avg_decide_s") or (round(sum(decides) / len(decides), 2) if decides else None),
            "final": ep.get("final") or final_stats,
            "steps": steps,
        })

    return {
        "id": match_id,
        "summary": {
            "started_utc": match.get("started_utc"),
            "ended_utc": match.get("ended_utc"),
            "seed": match.get("requested_seed", episode.get("seed")),
            "map": match.get("map"),
            "result": match.get("end_reason") or episode.get("result"),
            "winner": match.get("winner") or episode.get("winner"),
            "technical": bool(match.get("technical_failure")),
            "tick": match.get("tick", episode.get("ticks")),
            "duration_s": episode.get("duration_s"),
            "abort_reason": match.get("abort_reason"),
        },
        "config": config,
        "players": players,
    }


class Player:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.current: str | None = None
        self.started_at: float | None = None

    def status(self) -> dict:
        alive = bool(self.proc and self.proc.poll() is None)
        return {
            "current": self.current,
            "alive": alive,
            "pid": self.proc.pid if alive and self.proc else None,
            "started_at": self.started_at,
        }

    def stop(self) -> None:
        with self.lock:
            proc = self.proc
            self.proc = None
            self.current = None
            self.started_at = None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def start(self, match_id: str) -> dict:
        if not MATCH_ID_RE.match(match_id):
            return {"ok": False, "error": "invalid match id"}
        run_dir = (MATCHES / match_id).resolve()
        if MATCHES.resolve() not in run_dir.parents:
            return {"ok": False, "error": "match not found"}
        replay = run_dir / "game.orarep"
        if not replay.is_file():
            return {"ok": False, "error": "replay file missing"}

        with self.lock:
            proc = self.proc
            if proc and proc.poll() is None and self.current == match_id:
                # Already showing this match: keep the running player (and its camera
                # setup) instead of restarting it.
                return {"ok": True, "id": match_id, "pid": proc.pid, "reused": True}

        self.stop()
        PLAYER_LOG.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update({
            "DISPLAY": DISPLAY,
            "LIBGL_ALWAYS_SOFTWARE": "1",
            "DOTNET_ROLL_FORWARD": "LatestMajor",
        })
        cmd = [
            "dotnet", "bin/OpenRA.dll",
            f"Engine.EngineDir={OPENRA}",
            "Game.Mod=ra",
            "Game.Platform=Default",
            "Graphics.Mode=Windowed",
            "Graphics.WindowedSize=1280x960",
            "Graphics.ViewportDistance=Native",
            "Sound.Mute=True",
            f"Launch.Replay={replay}",
            "Launch.ReplayAutoExit=False",
            "Launch.ReplayFastForward=False",
        ]
        log = PLAYER_LOG.open("a", encoding="utf-8")
        log.write(f"\n=== {time.strftime('%Y-%m-%dT%H:%M:%S')} starting {match_id} ===\n")
        log.flush()
        proc = subprocess.Popen(
            cmd, cwd=OPENRA, env=env, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        with self.lock:
            self.proc = proc
            self.current = match_id
            self.started_at = time.time()

        time.sleep(1.5)
        if proc.poll() is not None:
            tail = ""
            try:
                tail = PLAYER_LOG.read_text(errors="replace")[-1500:]
            except Exception:
                pass
            with self.lock:
                self.proc = None
                self.current = None
                self.started_at = None
            return {"ok": False, "error": f"player exited with {proc.returncode}", "log": tail}
        return {"ok": True, "id": match_id, "pid": proc.pid}


PLAYER = Player()


def viewer_url(host: str) -> str:
    vhost = host
    if host.startswith(f"{HTTP_PORT}-"):
        vhost = f"{VIEWER_PORT}-{host[len(str(HTTP_PORT)) + 1:]}"
    elif host.endswith(f":{HTTP_PORT}"):
        vhost = f"{host[: -len(str(HTTP_PORT))]}{VIEWER_PORT}"
    hostname = host.split(":")[0]
    local = hostname in ("127.0.0.1", "localhost") or re.match(r"^\d+\.\d+\.\d+\.\d+$", hostname)
    scheme = "http" if local else "https"
    return (
        f"{scheme}://{vhost}/replay_mobile.html"
        "?scale=true&view_only=0"
    )


def page(viewer: str) -> str:
    return (ROOT / "index.html").read_text(encoding="utf-8").replace("__VIEWER_URL__", viewer)


class Handler(BaseHTTPRequestHandler):
    server_version = "OpenRAReplay/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} {fmt % args}", flush=True)

    def _send(self, code: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            host = self.headers.get("Host", "127.0.0.1:6080")
            self._send(200, page(viewer_url(host)).encode(), "text/html; charset=utf-8")
        elif path == "/api/replays":
            self._json(200, {"replays": list_replays()})
        elif path.startswith("/api/replays/"):
            match_id = urllib.parse.unquote(path[len("/api/replays/"):])
            try:
                self._json(200, replay_detail(match_id))
            except KeyError as exc:
                self._json(404, {"ok": False, "error": str(exc)})
        elif path == "/api/status":
            self._json(200, PLAYER.status())
        elif path == "/healthz":
            self._send(200, b"ok", "text/plain")
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/stop":
                PLAYER.stop()
                self._json(200, {"ok": True})
                return
            if path.startswith("/api/play/"):
                match_id = urllib.parse.unquote(path[len("/api/play/"):])
                self._json(200, PLAYER.start(match_id))
                return
            self._json(404, {"ok": False, "error": "not found"})
        except Exception as exc:
            self._json(500, {"ok": False, "error": str(exc)})


def main() -> None:
    print(f"replay service on :{HTTP_PORT}, display {DISPLAY}, viewer :{VIEWER_PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
