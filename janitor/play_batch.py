#!/usr/bin/env python3
"""Nightly batch runner: play N matches against a local OpenRA-RL server and
write one compact JSON episode per match.

    python play_batch.py --games 6 --steps-min 1200 --steps-max 2400

Each episode file is what the consolidation agent later digests:
summary numbers, a sampled timeline, and the final scoreboard.
"""

import argparse
import asyncio
import json
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

OPENRA_RL_DIR = Path(os.environ.get("OPENRA_RL_DIR", Path.home() / "openra-rl"))
sys.path.insert(0, str(OPENRA_RL_DIR))
sys.path.insert(0, str(OPENRA_RL_DIR / "examples"))

from openra_env.client import OpenRAEnv  # noqa: E402
from scripted_bot import ScriptedBot  # noqa: E402

SAMPLE_EVERY = 20  # steps between telemetry rows


def snapshot(obs, step, phase):
    return {
        "t": obs.tick,
        "step": step,
        "phase": phase,
        "cash": obs.economy.cash,
        "power": obs.economy.power_provided - obs.economy.power_drained,
        "harvesters": obs.economy.harvester_count,
        "units": len(obs.units),
        "combat": obs.military.active_unit_count,
        "bldgs": len(obs.buildings),
        "killed": obs.military.units_killed,
        "lost": obs.military.units_lost,
        "bldgs_killed": obs.military.buildings_killed,
        "bldgs_lost": obs.military.buildings_lost,
        "army_value": obs.military.army_value,
        "assets": obs.military.assets_value,
        "seen_enemy_units": len(obs.visible_enemies),
    }


async def play_one(env, game_no, max_steps):
    bot = ScriptedBot(verbose=False)
    t0 = time.time()
    result = await env.reset()
    obs = result.observation
    started = datetime.now(timezone.utc).isoformat()

    samples = [snapshot(obs, 0, bot.phase)]
    reward_total = result.reward or 0.0
    step = 0

    while not result.done and step < max_steps:
        action = bot.decide(result.observation)
        result = await env.step(action)
        step += 1
        reward_total += result.reward or 0.0
        obs = result.observation
        if step % SAMPLE_EVERY == 0:
            samples.append(snapshot(obs, step, bot.phase))

    return {
        "episode_id": f"ep-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-g{game_no:02d}",
        "game_no": game_no,
        "map": obs.map_info.map_name,
        "map_size": [obs.map_info.width, obs.map_info.height],
        "opponent": "beginner",
        "started_at": started,
        "duration_s": round(time.time() - t0, 1),
        "steps": step,
        "ticks": obs.tick,
        "done": bool(result.done),
        "result": obs.result or ("timeout" if not result.done else "unknown"),
        "reward_total": round(reward_total, 3),
        "final": snapshot(obs, step, bot.phase),
        "phase_counts": _phase_counts(samples),
        "samples": samples,
    }


def _phase_counts(samples):
    counts = {}
    prev = None
    for s in samples:
        if s["phase"] != prev:
            counts[s["phase"]] = counts.get(s["phase"], 0) + 1
            prev = s["phase"]
    return counts


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--games", type=int, default=6)
    ap.add_argument("--steps-min", type=int, default=1200)
    ap.add_argument("--steps-max", type=int, default=2400)
    ap.add_argument("--out", default="episodes")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    rand = random.Random(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    async with OpenRAEnv(base_url=args.url, message_timeout_s=600.0) as env:
        for i in range(1, args.games + 1):
            budget = rand.randint(args.steps_min, args.steps_max)
            ep = await play_one(env, i, budget)
            path = out / f"{ep['episode_id']}.json"
            path.write_text(json.dumps(ep, indent=1))
            f = ep["final"]
            print(
                f"[{i}/{args.games}] {ep['episode_id']}  "
                f"tick={ep['ticks']:>6}  {ep['duration_s']:>6.1f}s  "
                f"result={ep['result']:<8} reward={ep['reward_total']:>6.2f}  "
                f"kills={f['killed']} lost={f['lost']}  -> {path.name}"
            )


if __name__ == "__main__":
    asyncio.run(main())
