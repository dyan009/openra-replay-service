#!/usr/bin/env python3
"""Nightly batch: run N agent-vs-agent matches, then compress each run dir into
one small episode JSON for the consolidation agent.

    python night_batch.py --games 6 --out episodes

Needs a running headless daemon (scripts/run_agent_vs_agent.sh starts one, or
start it by hand -- see README). Each match writes a full run directory under
matches/: match.json, events.jsonl, per-player steps/receipts, the final
observation (300 KB of spatial tensor), and the replay. That is the mess the
janitor is supposed to clean.
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(os.environ.get("OPENRA_RL_DIR", Path.home() / "openra-rl"))
VENV = Path(os.environ.get("OPENRA_VENV", Path.home() / "venv-openra")) / "bin" / "python"
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_CHAT_URL = os.environ.get("LLM_CHAT_URL", f"{LLM_BASE_URL}/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")

PROFILES = [
    ("demo", "demo"),
    ("demo", "guided"),
    ("guided", "pure"),
    ("pure", "pure"),
]

CONFIG_TMPL = """match:
  map_name: singles.oramap
  bots: "Multi0:rl-agent,Multi1:rl-agent"
  seed: {seed}
  ticks_per_second: 25
  observation_interval: 5
  max_ticks: {ticks}
  fair_observation: true
  reveal_spawns: false
  max_wall_time_s: {wall}
  output_dir: {out_dir}

players:
{players}
"""

PLAYER_TMPL = """  - player_id: Multi{p}
    kind: llm
    name: {name}
    llm:
      base_url: {base_url}
      model: {model}
      api_key: {key}
      temperature: {temp}
      top_p: 0.9
      max_tokens: 700
      timeout_s: 60
      profile: {profile}
      attack_nudge: {nudge}
      attack_nudge_min_units: 6
      enable_thinking: true
"""


def read_jsonl(path, limit=None):
    if not path.exists():
        return []
    rows = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
                if limit and len(rows) >= limit:
                    break
    return rows


def compress(run_dir: Path, cfg) -> dict:
    match = json.loads((run_dir / "match.json").read_text())
    players = []
    for p in match.get("players", []):
        pid = p["player_id"]
        final = {}
        fp = run_dir / "players" / f"{pid}.final.json"
        if fp.exists():
            obs = json.loads(fp.read_text())
            final = {
                "cash": obs.get("economy", {}).get("cash", 0),
                "units": len(obs.get("units", [])),
                "bldgs": len(obs.get("buildings", [])),
                "killed": obs.get("military", {}).get("units_killed", 0),
                "lost": obs.get("military", {}).get("units_lost", 0),
                "bldgs_killed": obs.get("military", {}).get("buildings_killed", 0),
                "army_value": obs.get("military", {}).get("army_value", 0),
                "explored": obs.get("explored_percent", 0),
            }
        steps = read_jsonl(run_dir / "players" / f"{pid}.steps.jsonl")
        decides = [s.get("decide_s", 0) for s in steps if s.get("decide_s")]
        accepted = [s for s in steps if s.get("accepted")]
        players.append({
            "id": pid,
            "name": p.get("name"),
            "profile": p.get("profile"),
            "faction": p.get("faction"),
            "decisions": len(steps),
            "accepted": len(accepted),
            "avg_decide_s": round(sum(decides) / len(decides), 2) if decides else None,
            "final": final,
        })

    events = read_jsonl(run_dir / "events.jsonl")
    ev_counts = {}
    for e in events:
        ev_counts[e.get("event", "?")] = ev_counts.get(e.get("event", "?"), 0) + 1

    sizes = {p.name: p.stat().st_size for p in run_dir.rglob("*") if p.is_file()}
    total_ticks = match.get("tick") or match.get("max_ticks", 0) or 0
    m0 = players[0]["final"] if players else {}
    m1 = players[1]["final"] if len(players) > 1 else {}

    return {
        "episode_id": f"m6-{run_dir.name}",
        "match_id": run_dir.name,
        "map": match.get("map"),
        "seed": match.get("requested_seed", cfg["seed"]),
        "started_at": match.get("started_utc"),
        "ticks": total_ticks,
        "duration_s": round(sum(sizes.values()) / 1e6, 2),  # placeholder overwritten below
        "result": match.get("end_reason"),
        "winner": match.get("winner") or None,
        "technical": match.get("technical", False),
        "players": players,
        "events": ev_counts,
        "artifact_bytes": {
            "total": sum(sizes.values()),
            "final_obs": sum(v for k, v in sizes.items() if k.endswith(".final.json")),
            "steps": sum(v for k, v in sizes.items() if k.endswith(".steps.jsonl")),
            "replay": sizes.get("game.orarep", 0),
        },
        # fields the consolidation digest reads
        "final": {
            "cash": m0.get("cash", 0),
            "killed": m0.get("killed", 0) + m1.get("killed", 0),
            "lost": m0.get("lost", 0) + m1.get("lost", 0),
            "bldgs": m0.get("bldgs", 0) + m1.get("bldgs", 0),
            "army_value": max(m0.get("army_value", 0), m1.get("army_value", 0)),
        },
        "reward_total": 0.0,
    }


def digest_line(ep: dict) -> str:
    ps = " | ".join(
        f"{p['name']}({p['profile']}): {p['decisions']} decisions, "
        f"{p['accepted']} accepted, avg {p['avg_decide_s']}s, "
        f"killed={p['final'].get('killed')}, lost={p['final'].get('lost')}, "
        f"bldgs={p['final'].get('bldgs')}, army=${p['final'].get('army_value')}"
        for p in ep["players"]
    )
    return (
        f"{ep['match_id']} seed={ep['seed']} {ep['map']}: ends {ep['result']} at "
        f"tick {ep['ticks']}, winner={ep['winner']}, technical={ep['technical']}; {ps}; "
        f"artifacts {ep['artifact_bytes']['total']//1024} KB"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=6)
    ap.add_argument("--ticks", type=int, default=1500)
    ap.add_argument("--wall", type=int, default=110)
    ap.add_argument("--out", default="episodes")
    ap.add_argument("--matches", default="matches")
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--seeds", default="42,101,202,303,404,505,606,707")
    ap.add_argument("--start", type=int, default=0, help="skip the first N games (resume)")
    args = ap.parse_args()

    key = args.api_key or os.environ.get("LLM_API_KEY")
    if not key:
        sys.exit("set LLM_API_KEY or pass --api-key")

    seeds = [int(s) for s in args.seeds.split(",")]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    matches = Path(args.matches).resolve()
    matches.mkdir(parents=True, exist_ok=True)
    tmp = Path("/tmp/janitor-configs")
    tmp.mkdir(exist_ok=True)

    for i in range(args.start, args.games):
        seed = seeds[i % len(seeds)]
        pa, pb = PROFILES[i % len(PROFILES)]
        players = "\n".join(
            PLAYER_TMPL.format(
                p=idx, name=name, key=key, temp=round(0.5 + 0.1 * idx, 1),
                profile=profile, nudge="true" if profile == "demo" else "false",
                base_url=LLM_CHAT_URL, model=LLM_MODEL,
            )
            for idx, (name, profile) in enumerate([(f"Savant-A{i+1}", pa), (f"Savant-B{i+1}", pb)])
        )
        cfg_path = tmp / f"night-{i:02d}.yaml"
        cfg_path.write_text(
            CONFIG_TMPL.format(
                seed=seed, ticks=args.ticks, wall=args.wall,
                out_dir=matches, players=players,
            )
        )

        before = {p.name for p in matches.iterdir() if p.is_dir()}
        started = datetime.now(timezone.utc)
        print(f"\n=== game {i+1}/{args.games} seed={seed} {pa} vs {pb} ===", flush=True)
        proc = subprocess.run(
            [str(VENV), "-u", "-m", "openra_env.multi_agent", "--config", str(cfg_path)],
            cwd=REPO, capture_output=True, text=True,
            timeout=args.wall + 180,  # the runner can hang in cleanup; bound it
        )
        tail = "\n".join(proc.stdout.strip().splitlines()[-2:])
        print(tail, flush=True)
        if proc.returncode != 0:
            print(proc.stderr[-800:], flush=True)

        new = [p for p in matches.iterdir() if p.is_dir() and p.name not in before]
        if not new:
            print("  no run dir produced, skipping", flush=True)
            continue
        run_dir = max(new, key=lambda p: p.stat().st_mtime)
        ep = compress(run_dir, {"seed": seed})
        ep["duration_s"] = round((datetime.now(timezone.utc) - started).total_seconds(), 1)
        ep["digest"] = digest_line(ep)
        (out / f"{ep['episode_id']}.json").write_text(json.dumps(ep, indent=1))
        print(f"  -> {out / ep['episode_id']}.json  ({ep['duration_s']}s)", flush=True)


if __name__ == "__main__":
    main()
