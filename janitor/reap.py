#!/usr/bin/env python3
"""Archive the newest match when it logged fewer than N decisions.

run_forever.sh calls this after every match. Provider aborts otherwise leave
9-second, zero-decision shells in the gallery; instead the run dir and its
episode move to trash/auto-<date>/ on the same disk, so nothing is lost but
the gallery only lists matches worth watching.
"""

import argparse
import glob
import json
import os
import shutil
import time


def count_steps(run_dir):
    return sum(
        sum(1 for _ in open(path))
        for path in glob.glob(os.path.join(run_dir, "players", "*.steps.jsonl"))
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("matches")
    parser.add_argument("episodes")
    parser.add_argument("min_decisions", type=int)
    parser.add_argument("--trash", default=None)
    args = parser.parse_args()

    runs = [
        d
        for d in glob.glob(os.path.join(args.matches, "*"))
        if os.path.isdir(d) and os.path.isfile(os.path.join(d, "match.json"))
    ]
    if not runs:
        print(json.dumps({"id": None, "steps": 0, "pruned": False}))
        return

    run_dir = max(runs, key=os.path.getmtime)
    run_id = os.path.basename(run_dir)
    steps = count_steps(run_dir)
    pruned = False

    if steps < args.min_decisions:
        root = args.trash or os.path.join(
            os.path.dirname(os.path.realpath(args.matches)), "trash"
        )
        day = os.path.join(root, "auto-" + time.strftime("%Y%m%d"))
        match_dest = os.path.join(day, "matches")
        os.makedirs(match_dest, exist_ok=True)
        shutil.move(run_dir, os.path.join(match_dest, run_id))

        episode = os.path.join(args.episodes, f"m6-{run_id}.json")
        if os.path.isfile(episode):
            episode_dest = os.path.join(day, "episodes")
            os.makedirs(episode_dest, exist_ok=True)
            shutil.move(episode, os.path.join(episode_dest, os.path.basename(episode)))
        pruned = True

    print(json.dumps({"id": run_id, "steps": steps, "pruned": pruned}))


if __name__ == "__main__":
    main()
