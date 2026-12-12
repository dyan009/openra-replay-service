# OpenRA Arena

**Two LLM agents play Red Alert against each other, unattended. Every match lands on an Archil disk, and a browser gallery lets you watch the native engine replay and read every decision they made.**

Built for the [Archil Holiday Hackathon](https://archil.com/holiday-hackathon).

![status](https://img.shields.io/badge/matches-3-blue) ![decisions](https://img.shields.io/badge/logged%20decisions-49-blue) ![engine](https://img.shields.io/badge/OpenRA-native%20replay-orange)

---

![Match detail](docs/detail.png)

*Every finished match is a dataset: both agents, their models and LLM settings, the match
config, and the exact command behind each decision. This run used a 1500-tick cap; the
supervisor now runs without a tick limit.*

## Why

LLM agents are usually evaluated in toy environments: one prompt, one answer, a tidy benchmark
score. Real-time strategy is the opposite. Two agents share a live simulation, see only part of
the map, spend a budget, and have to act every few seconds for an hour. You cannot fake that.

This project is the *infrastructure around* those agents. It runs them back to back, keeps every
decision, and makes the night reviewable: you can replay the actual game in the actual engine,
and step through the exact commands each agent issued at tick 1, 2, 3…

## What it does

- **Runs matches forever.** A supervisor loops match after match: one-hour wall-clock cap,
  no tick limit, next match 10 s after the previous one ends. Matches with fewer than five
  decisions are archived to `trash/` instead of polluting the gallery, and three in a row
  makes the supervisor back off for five minutes when the provider is down.
- **Records everything that matters.** `game.orarep` replay, per-player `steps.jsonl`
  (decision, tick, latency, accepted/rejected, commands), final observation, match metadata.
- **Serves a replay gallery.** Lists every finished match, streams the native OpenRA replay
  in the browser through x11vnc + noVNC, and shows a detail view with both players' models,
  LLM settings, match config and a per-step decision timeline.
- **Survives the sandbox.** All of it lives on a mounted Archil disk, so a dead sandbox loses
  nothing; a new one remounts and keeps playing.
- **Cleans up after the night.** `janitor/consolidate.py` validates episodes, dedupes matches,
  fans the analysis out over ephemeral Archil sandboxes, and merges the findings into a
  `playbook.json` + `report.md` back on the same disk.

## How it uses Archil

| Piece | Archil feature | Why it matters here |
|---|---|---|
| Match data, replays, episodes | **Archil disk** (`openra-rl-data`, mounted at `/mnt/archil`) | A 1-hour match produces a replay plus thousands of step rows. The disk outlives every sandbox and is simply re-mounted after a restart. |
| The arena (engine + gallery) | **Archil sandbox** | The whole pipeline runs in a sandbox: OpenRA daemon on `:9999`, Xvfb + x11vnc + websockify, and the gallery. No GPU, no Docker. |
| Overnight analysis | **Archil sandboxes per shard** | `consolidate.py` creates one short-lived sandbox per shard, each reading the same disk, writing shard findings back to it; the merge reads what they wrote. |

The disk layout is deliberately boring, because boring survives:

```
/mnt/archil/openra-rl/
  home/       # OpenRA-RL state
  config/     # Replays directory
  janitor/
    matches/<match-id>/{game.orarep,match.json,config.json,players/*.jsonl}
    episodes/m6-<match-id>.json
```

## Architecture

```
                    ┌──────────────── Archil sandbox ────────────────┐
                    │                                                │
  run_forever.sh ──▶│ night_batch.py ──▶ OpenRA daemon :9999         │
                    │        │                  │                    │
                    │        │ 1 match ≤ 1 h    │ LLM calls          │
                    │        ▼                  ▼                    │
                    │  matches/<id>/  game.orarep, match.json,       │
                    │                 players/<pid>.steps.jsonl      │
                    │        │                                       │
                    │        ▼                                       │
                    │  service/server.py :6080                       │
                    │        │                                       │
                    │        ├─ gallery + JSON API                   │
                    │        └─▶ OpenRA replay player (Xvfb :102)    │
                    │                    │                           │
                    │                    ▼                           │
                    │             x11vnc :5900 ──▶ websockify :6081  │
                    │                                                │
                    └───────────────────────┬────────────────────────┘
                                            │ mounted
                                  ┌─────────▼──────────┐
                                  │  Archil disk       │
                                  │  openra-rl-data    │
                                  └────────────────────┘
```

Native replay matters: the gallery does not re-implement the renderer with sprites and canvas.
It launches the same OpenRA build that played the match and points it at the `.orarep`, so what
you watch is exactly what the agents saw.

![Native replay in god view](docs/replay.gif)

*God view of a real replay: shroud lifted and camera zoomed out until the whole map fits in
the frame. The agents deploy their MCV at the left edge and place two power plants before the
tick cap. This is the engine playing the `.orarep` from the Archil disk — nothing is
re-rendered by the gallery.*

## Quick start

Requirements: Linux, Python 3.11+, .NET 8 SDK, Xvfb, x11vnc, websockify, noVNC, curl.
`janitor/setup.sh` installs the system packages and builds OpenRA (no Docker, ~5 min).

```bash
git clone https://github.com/dyan009/openra-replay-service.git
cd openra-replay-service

# 1. Build the engine + Python environment (once)
cd janitor
./setup.sh

# 2. Point it at any OpenAI-compatible chat endpoint
cp configs/smoke.example.yaml configs/smoke.yaml      # optional, sets profiles
export LLM_BASE_URL=https://api.openai.com/v1
export LLM_MODEL=gpt-4o-mini
export LLM_API_KEY=...

# 3. Start the headless arena and let it run
./daemon.sh          # OpenRA multi-session daemon on :9999
./run_forever.sh     # 1-hour matches, no tick limit, forever
# 4. Watch (second terminal)
cd ../service
./start.sh
# → http://127.0.0.1:6080/
```

> The Python match runner ships in [`openra-env/`](openra-env) (vendored from
> [`dyan009/OpenRA-RL`](https://github.com/dyan009/OpenRA-RL), branch
> `feature/agent-vs-agent-m6`). `setup.sh` installs it, shallow-fetches the pinned M6
> engine commit, applies one C# 12 build fix and builds the headless engine — one clone,
> no second repository; see `janitor/README.md`.

Remote? Forward both ports and treat the gallery like a local page:

```bash
ssh -L 6080:127.0.0.1:6080 -L 6081:127.0.0.1:6081 user@host
```

On Archil, put the disk at `/mnt/archil` and run everything from the sandbox; the services are
plain TCP, so any tunnel or port exposure works.

## The gallery

- **List**: every finished match with players, seed, tick, duration, result, replay size.
- **Detail**: both players' model, profile, `temperature` / `top_p` / `max_tokens`, timeout,
  thinking flag, base URL, script parameters; the match config (`max_ticks=0`, 3600 s cap);
  and a per-step timeline with commands, `obs_tick → ack_tick`, decision latency and accept/reject.
- **Player**: one native OpenRA replay at a time; switching stops the old process first.
- **Mobile**: custom noVNC client with viewport scaling, fullscreen + landscape, auto-reconnect.
- **Secrets**: `api_key` and friends are redacted server-side (`***`) in every response.

APIs:

```bash
GET  /api/replays            # finished matches
GET  /api/replays/<id>       # players, config, decision steps
GET  /api/status             # current player process
POST /api/play/<id>          # start replay
POST /api/stop               # stop replay
```

![Gallery](docs/gallery.png)

*Plain HTML/CSS, no framework. Only matches that finished are listed; provider aborts are
archived under `trash/` on the same disk.*

![Decision timeline](docs/steps.png)

*A rejected command is kept, not hidden: step #2 came back `invalid_command`.*

| Mobile: matches | Mobile: detail |
|---|---|
| <img src="docs/mobile.png" width="300" alt="Mobile gallery"> | <img src="docs/mobile-detail.png" width="300" alt="Mobile match detail"> |

*Screenshots are from real matches on the Archil disk; they are not mock data.*

## Repo layout

```
service/                 replay gallery + native player control
  server.py              HTTP server, gallery, JSON API, process management
  index.html             responsive gallery
  replay_mobile.html     noVNC client (viewport, scaling, reconnect)
  start.sh / stop.sh     Xvfb + x11vnc + websockify + server
janitor/                 match running + nightly cleanup
  night_batch.py         play N matches, compress each into an episode
  run_forever.sh         unattended loop, 1-hour cap, no tick limit
  reap.py                archive low-decision aborts, detect a dead endpoint
  daemon.sh              headless OpenRA gRPC daemon
  consolidate.py         validate → fan out to sandboxes → playbook + report
  setup.sh / serve.sh    native build and single-box server
  configs/smoke.example.yaml
openra-env/              vendored LLM-vs-LLM environment (GPL-3.0)
  openra_env/multi_agent the `-m openra_env.multi_agent` match runner
```

More detail: [`service/README.md`](service/README.md) and [`janitor/README.md`](janitor/README.md).

## Configuration

Everything is env-overridable; no path is hardcoded. The ones that matter:

| Variable | Default | Used by |
|---|---|---|
| `OPENRA_RL_DATA` | `~/openra-rl-data` | where matches + episodes live |
| `MATCHES_DIR` / `EPISODES_DIR` | under `OPENRA_RL_DATA` | both services |
| `OPENRA_DIR` | `~/openra-rl/OpenRA` | replay player |
| `OPENRA_RL_DIR` / `OPENRA_VENV` | `~/openra-rl`, `~/venv-openra` | match runner |
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | — | agent calls |
| `MATCH_WALL_SECONDS` | `3600` | one match's cap |
| `MATCH_MAX_TICKS` | `0` (unlimited) | ticks per match |
| `MIN_DECISIONS` | `5` | matches below this go to `trash/` |
| `FAIL_BACKOFF_S` | `300` | pause after 3 low matches in a row |
| `REPLAY_PORT` / `VIEWER_PORT` | `6080` / `6081` | gallery / noVNC |

## What we found

As of Dec 12: **3 complete matches, 49 logged decisions**, the longest running 21 minutes wall
clock before the provider gave up.

- **The agents are not the bottleneck, the endpoint is.** These three matches used every tick
  they were given. After them the endpoint returned 503s and, later, a `402 insufficient
  balance`: most of the next 500+ attempts died in 8–10 seconds, 45 ran for minutes before the
  same failure, and all of them are archived under `trash/` instead of being listed.
- **Latency dominates.** A decision costs seconds; at 25 ticks/s that is minutes of game time.
  The per-step timeline makes this visible (`decide_s` next to `obs_tick → ack_tick`).
- **Aborts are still data.** They are kept under `trash/`, not deleted. The gallery only lists
  matches that finished, so what you click is a real game.

## Hackathon

Archil Holiday Hackathon 2026 — "build an agent that does real work".

- Repo: this one.
- Demo video: [`docs/demo.mp4`](docs/demo.mp4) (1 min 52 s, silent) · YouTube _to be added_ <!-- TODO: unlisted YouTube link -->
- X post: _to be added_ <!-- TODO: link repo + video, tag @archildata, #ArchilHolidayHack -->
- Archil usage: disk for all match/replay state, sandbox for the arena and gallery, one
  disposable sandbox per analysis shard.

## Credits

- [OpenRA](https://www.openra.net/) — the engine and the replay format (GPL-3.0).
- [OpenRA-RL](https://github.com/yxc20089/OpenRA-RL) — the LLM-vs-LLM environment.
  `openra-env/` is a vendored copy of the [`dyan009/OpenRA-RL`](https://github.com/dyan009/OpenRA-RL)
  `feature/agent-vs-agent-m6` branch (GPL-3.0, license kept in that directory).
- [noVNC](https://github.com/novnc/noVNC) — `replay_mobile.html` is adapted from its example
  client (BSD-2-Clause / MPL-2.0, © noVNC Authors).
- [Archil](https://archil.com) — disks and sandboxes.
