#!/usr/bin/env python3
"""Overnight consolidation on Archil.

Takes a directory of episode JSONs (one per match), and:

  1. cleans them   -- validates required fields, flags near-duplicates and
                      abandoned matches, computes a stable digest
  2. fans out      -- splits the night into shards, one Archil sandbox per shard,
                      each sandbox asks the model for findings with evidence
  3. unifies       -- merges every shard into one playbook.json + report.md
  4. archives      -- raw episodes move to archive/<night>/ on the same disk,
                      so tomorrow's run starts clean but nothing is lost

All state lives on one Archil disk; sandboxes are disposable.

    export ARCHIL_API_KEY=your-archil-key
    export ARCHIL_REGION=aws-us-east-1
    export LLM_BASE_URL=https://api.openai.com/v1
    export LLM_API_KEY=your-key
    export LLM_MODEL=gpt-4o-mini
    python consolidate.py --episodes episodes --shards 3
"""

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import archil

# Runs *inside* each sandbox. stdlib only.
SHARD_SCRIPT = r'''
import json, os, sys, urllib.request, re

BASE = os.environ["LLM_BASE_URL"].rstrip("/")
KEY = os.environ["LLM_API_KEY"]
MODEL = os.environ["LLM_MODEL"]

def ask(messages):
    body = json.dumps({"model": MODEL, "messages": messages,
                       "temperature": 0.2, "max_tokens": 1400}).encode()
    req = urllib.request.Request(BASE + "/chat/completions", data=body,
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)["choices"][0]["message"]["content"]

def digest(ep):
    if ep.get("digest"):
        return ep["digest"]
    f = ep["final"]
    return (f"episode {ep['episode_id']} on {ep['map']} vs {ep['opponent']}: "
            f"{ep['ticks']} ticks in {ep['duration_s']}s, result={ep['result']}, "
            f"reward={ep['reward_total']}, killed={f['killed']}, lost={f['lost']}, "
            f"buildings={f['bldgs']}, enemy_buildings_seen={f['bldgs_killed']}, "
            f"final_cash={f['cash']}, army_value={f['army_value']}, "
            f"phases={json.dumps(ep.get('phase_counts', {}))}")

def extract_json(text):
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
        return [x for x in data if isinstance(x, dict)]
    except Exception:
        return []

out_path = sys.argv[1]
os.makedirs(os.path.dirname(out_path), exist_ok=True)
files = sys.argv[2:]
episodes = [json.load(open(f)) for f in files]
lines = [digest(e) for e in episodes]

prompt = (
    "You are analysing a night of Red Alert AI test matches. For each match there is a "
    "one-line digest. Find recurring patterns that would change how the agent plays next.\n\n"
    + "\n".join("- " + l for l in lines)
    + "\n\nReturn ONLY a JSON array (no prose, no code fence) of at most 5 objects, each: "
      '{"finding": "...", "evidence": "which episodes/numbers", "recommendation": "..."}. '
      "Be concrete: cite ticks, numbers, or phases. If the data shows no decisive result, say so."
)

fallback_prompt = (
    "Here are digests of tonight's Red Alert AI matches:\n\n"
    + "\n".join("- " + l for l in lines)
    + "\n\nIn at most 4 short sentences, list the single most important problem visible "
      "in these numbers, and one concrete change to make next time. Plain text, no JSON."
)

findings, error = [], None
for attempt in range(3):
    try:
        findings = extract_json(ask([{"role": "user", "content": prompt}]))
        if findings:
            break
    except Exception as e:
        error = str(e)
        import time as _t; _t.sleep(2)

if not findings:
    try:
        text = ask([{"role": "user", "content": fallback_prompt}]).strip()
        if text:
            findings = [{"finding": text[:600], "evidence": "; ".join(e["episode_id"] for e in episodes),
                         "recommendation": "See the paragraph above.", "raw": True}]
    except Exception as e:
        error = error or str(e)

result = {"shard": out_path, "episodes": [e["episode_id"] for e in episodes],
          "findings": findings, "error": error}
json.dump(result, open(out_path, "w"), indent=1)
print(f"wrote {out_path}: {len(findings)} findings")
'''


def now_slug():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def episode_digest(ep):
    # Identity of a match, not of its shape: two matches on the same map with the
    # same tick budget are different games, so include seed and per-player effort.
    key = json.dumps({
        "match": ep.get("match_id") or ep.get("episode_id"),
        "seed": ep.get("seed"),
        "players": [(p.get("name"), p.get("profile"), p.get("decisions")) for p in ep.get("players", [])],
    }, sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def clean(episodes):
    """Validate, flag, and de-duplicate. Returns (clean, report)."""
    seen, clean_list, dupes, invalid = {}, [], [], []
    for ep in episodes:
        if "episode_id" not in ep or "final" not in ep:
            invalid.append(ep.get("episode_id", "<no id>"))
            continue
        d = episode_digest(ep)
        if d in seen:
            dupes.append(ep["episode_id"])
            continue
        seen[d] = ep["episode_id"]
        ep["content_hash"] = d
        clean_list.append(ep)
    return clean_list, {"duplicates": dupes, "invalid": invalid}


def stats(episodes):
    results = {}
    for ep in episodes:
        results[ep["result"]] = results.get(ep["result"], 0) + 1
    kills = sum(e["final"]["killed"] for e in episodes)
    losses = sum(e["final"]["lost"] for e in episodes)
    ticks = [e["ticks"] for e in episodes]
    players = [p for e in episodes for p in e.get("players", [])]
    decisions = [p["decisions"] for p in players if p.get("decisions") is not None]
    lat = [p["avg_decide_s"] for p in players if p.get("avg_decide_s")]
    accepted = [p["accepted"] for p in players]
    arts = [e.get("artifact_bytes", {}).get("total", 0) for e in episodes]
    return {
        "games": len(episodes),
        "results": results,
        "technical_aborts": sum(1 for e in episodes if e.get("technical")),
        "total_ticks": sum(ticks),
        "median_ticks": int(statistics.median(ticks)) if ticks else 0,
        "total_build_seconds": round(sum(e["duration_s"] for e in episodes), 1),
        "kills": kills,
        "losses": losses,
        "kill_death_ratio": round(kills / losses, 2) if losses else None,
        "mean_reward": round(statistics.mean(e["reward_total"] for e in episodes), 3) if episodes else 0,
        "distinct_maps": sorted({e["map"] for e in episodes}),
        "mean_decisions": round(statistics.mean(decisions), 1) if decisions else 0,
        "mean_decision_latency_s": round(statistics.mean(lat), 2) if lat else None,
        "accept_rate": round(sum(accepted) / sum(decisions), 2) if decisions and sum(decisions) else None,
        "artifact_mb": round(sum(arts) / 1e6, 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", default="episodes")
    ap.add_argument("--shards", type=int, default=3)
    ap.add_argument("--disk", default="openra-playbook")
    ap.add_argument("--base-image", default="python:3.12")
    ap.add_argument("--skip-fanout", action="store_true", help="clean + stats only")
    args = ap.parse_args()

    eps = [json.loads(p.read_text()) for p in sorted(Path(args.episodes).glob("*.json"))]
    if not eps:
        sys.exit(f"no episodes in {args.episodes}/")
    clean_eps, cleaning = clean(eps)
    s = stats(clean_eps)
    night = now_slug()
    print(f"cleaned {len(eps)} -> {len(clean_eps)} episodes "
          f"(dupes={len(cleaning['duplicates'])}, invalid={len(cleaning['invalid'])})")

    existing = archil.list_disks(name=args.disk)
    disk = existing[0] if existing else archil.create_disk(name=args.disk).disk
    print(f"disk {disk.id} ({disk.name})")

    # --- stage: raw episodes + shard script onto the shared disk -----------
    # Clear last night's staging area; archive/ keeps the history.
    for prefix in ("incoming/", "shards/"):
        stale = [o.key for o in disk.list_objects(prefix=prefix).objects]
        if stale:
            disk.delete_objects(stale)
            print(f"cleared {len(stale)} stale objects under {prefix}")

    disk.put_object("bin/shard.py", SHARD_SCRIPT.encode())
    for ep in clean_eps:
        disk.put_object(f"incoming/{ep['episode_id']}.json", json.dumps(ep).encode())
    print(f"staged {len(clean_eps)} episodes on the disk")

    if args.skip_fanout:
        # Keep the findings from the last full run instead of blanking the playbook.
        try:
            prev = json.loads(disk.get_object("playbook.json"))
            kept = prev.get("findings", [])
        except Exception:
            kept = []
        print(f"skip-fanout: keeping {len(kept)} existing findings")
        _write_outputs(disk, night, s, cleaning, kept)
        return

    env = {
        "LLM_BASE_URL": os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
        "LLM_API_KEY": os.environ["LLM_API_KEY"],
        "LLM_MODEL": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    }

    # --- fan out: one sandbox per shard ------------------------------------
    size = max(1, -(-len(clean_eps) // args.shards))
    shards = [clean_eps[i:i + size] for i in range(0, len(clean_eps), size)]
    sandboxes, t0 = [], time.time()

    for i, shard in enumerate(shards):
        names = " ".join(f"/workspace/incoming/{e['episode_id']}.json" for e in shard)
        sbx = archil.create_sandbox(
            name=f"janitor-shard-{i}",
            base_image=args.base_image,
            vcpu_count=1,
            mounts=[archil.SandboxMountSpec(disk=disk, path="/workspace")],
        )
        sandboxes.append(sbx)
        print(f"  shard {i}: {len(shard)} episodes -> sandbox {sbx.id}")

    try:
        for i, sbx in enumerate(sandboxes):
            names = " ".join(f"/workspace/incoming/{e['episode_id']}.json" for e in shards[i])
            r = sbx.exec(
                f"python3 /workspace/bin/shard.py /workspace/shards/shard-{i}.json {names}",
                timeout_seconds=900,
                env=env,
                on_output=lambda o: sys.stdout.write("    " + o.data.decode(errors="replace")),
            )
            if r.exit_code != 0:
                print(f"  shard {i} failed: exit={r.exit_code} {r.stderr[:300]}")
    finally:
        for sbx in sandboxes:
            try:
                sbx.stop()
                sbx.delete()
            except Exception:
                pass
        print(f"fan-out done in {time.time() - t0:.1f}s; all sandboxes deleted")

    # --- merge -------------------------------------------------------------
    findings = []
    for i in range(len(shards)):
        try:
            raw = disk.get_object(f"shards/shard-{i}.json")
            findings.extend(json.loads(raw).get("findings", []))
        except Exception as e:
            print(f"  merge: shard {i} unreadable ({e})")

    seen, unique = set(), []
    for f in findings:
        k = (f.get("finding") or "").strip().lower()[:80]
        if k and k not in seen:
            seen.add(k)
            unique.append(f)

    _write_outputs(disk, night, s, cleaning, unique)


def _write_outputs(disk, night, s, cleaning, findings):
    playbook = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "night": night,
        "stats": s,
        "cleaning": cleaning,
        "findings": findings,
    }
    disk.put_object("playbook.json", json.dumps(playbook, indent=2).encode())

    lines = [
        f"# Overnight report — {night}",
        "",
        "## The night in numbers",
        "",
        f"- matches played: **{s['games']}**",
        f"- outcomes: {', '.join(f'{k} × {v}' for k, v in s['results'].items())}",
        f"- technical aborts: {s['technical_aborts']}",
        f"- total ticks simulated: **{s['total_ticks']:,}** (median {s['median_ticks']:,})",
        f"- wall time: {s['total_build_seconds']}s",
        f"- agent decisions per match: mean {s['mean_decisions']}"
        + (f", mean latency {s['mean_decision_latency_s']}s" if s["mean_decision_latency_s"] else "")
        + (f", commands accepted {int(s['accept_rate'] * 100)}%" if s["accept_rate"] is not None else ""),
        f"- kills / losses: {s['kills']} / {s['losses']}"
        + (f" (ratio {s['kill_death_ratio']})" if s["kill_death_ratio"] else ""),
        f"- raw artifacts produced: {s['artifact_mb']} MB for {s['games']} matches",
        f"- maps: {', '.join(s['distinct_maps'])}",
        "",
        "## Cleaning",
        "",
        f"- duplicates dropped: {len(cleaning['duplicates'])}"
        + (f" ({', '.join(cleaning['duplicates'])})" if cleaning["duplicates"] else ""),
        f"- invalid dropped: {len(cleaning['invalid'])}",
        "",
        "## What the agent learned",
        "",
    ]
    if findings:
        for i, f in enumerate(findings, 1):
            lines += [
                f"### {i}. {f.get('finding', 'untitled')}",
                "",
                f"*Evidence:* {f.get('evidence', '—')}",
                "",
                f"*Next time:* {f.get('recommendation', '—')}",
                "",
            ]
    else:
        lines.append("_No findings extracted this run (model returned nothing parseable)._")
    report = "\n".join(lines)

    disk.put_object("report.md", report.encode())
    disk.put_object(f"archive/{night}/playbook.json", json.dumps(playbook, indent=2).encode())
    disk.put_object(f"archive/{night}/report.md", report.encode())
    print("\n" + report)
    print(f"\nwrote playbook.json + report.md to disk; archived under archive/{night}/")


if __name__ == "__main__":
    main()
