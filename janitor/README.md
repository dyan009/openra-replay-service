# Overnight Playbook — an agent that cleans up after a night of Red Alert

A nightly pipeline on top of the [OpenRA-RL](https://github.com/yxc20089/OpenRA-RL)
M6 environment (LLM vs LLM, real time, headless), vendored in
[`../openra-env`](../openra-env) so this repo runs on its own.

```
night  batch runner plays N agent-vs-agent matches
       -> matches/<run-id>/  match.json, events.jsonl, per-player steps.jsonl,
                             receipts.jsonl, 300 KB final observations, replays
       -> episodes/<id>.json  one compact record per match (what the janitor reads)

00:00  the janitor, on Archil
       clean    validate, drop duplicates, flag technical aborts
       fan out  one sandbox per shard, each asks the model what went wrong
       unify    merge every shard into playbook.json + report.md
       archive  everything lands under archive/<night>/ on the same disk

07:00  read report.md. Next night starts from the playbook.
```

The point is not "an agent plays a game". It is **an agent that turns a night of raw
telemetry into decisions**, while the raw data and the conclusions live on a disk that
outlives every sandbox that touched it.

## Why Archil is load-bearing

| Need | Why a single VM doesn't fit |
|---|---|
| Burst of parallel readers | One shard per sandbox, alive for ~90 seconds, then gone |
| Shared ground truth | Every shard writes to the same disk; the merge reads what they wrote |
| Cross-night memory | `playbook.json` must still be there tomorrow, mountable from the playing box |
| Cheap idle | Nothing runs between nights, but the disk keeps everything |

## Layout

```
setup.sh          build OpenRA + the Python env natively (no Docker)
serve.sh          Xvfb + headless OpenRA-RL HTTP server on :8000
daemon.sh         headless gRPC daemon on :9999 (agent-vs-agent matches)
night_batch.py    play N matches, compress each run dir into episodes/*.json
run_forever.sh    unattended loop: one match after another, 1h cap each
consolidate.py    clean -> fan out on Archil -> playbook.json + report.md
configs/          match YAMLs (per-seed, per-profile)
```

Recorded matches are meant to be watched with the sibling
[`service/`](../service) replay gallery.

## Run it

```bash
# once: installs the vendored openra-env/ package + builds the pinned engine
./setup.sh

# every night (or use ./run_forever.sh for an unattended loop)
./daemon.sh
cp configs/smoke.example.yaml configs/smoke.yaml   # then set api_key
python night_batch.py --games 6 --ticks 1500 --wall 100 --out episodes

# unattended: archives matches with <5 decisions to trash/ and backs off
# for 5 minutes after three dead matches in a row
./run_forever.sh

export ARCHIL_API_KEY=key-...
export ARCHIL_REGION=aws-us-east-1
export LLM_BASE_URL=https://api.openai.com/v1
export LLM_API_KEY=<your-api-key>
export LLM_MODEL=gpt-4o-mini
python consolidate.py --episodes episodes --shards 3
```

What ends up on the disk:

```
incoming/            raw episode records staged for this night
bin/shard.py         the per-sandbox worker (stdlib only)
shards/shard-0.json  findings + the evidence each one cites
playbook.json        merged, canonical state
report.md            the human-readable version
archive/<night>/     immutable copy, so a bad night is reproducible
```

## Episode format (what the janitor reads)

```json
{
  "episode_id": "m6-20261212-040114-ad90fa",
  "seed": 42,
  "ticks": 1500,
  "result": "tick_limit",
  "winner": null,
  "technical": false,
  "players": [
    {"name": "Savant-A1", "profile": "demo", "decisions": 6, "accepted": 6,
     "avg_decide_s": 4.2, "final": {"cash": 4553, "bldgs": 3, "killed": 0, "lost": 0}}
  ],
  "artifact_bytes": {"total": 668000, "final_obs": 586000, "replay": 41000},
  "digest": "m6-... seed=42 singles.oramap: ends tick_limit at tick 1500; ..."
}
```

`digest` is the line the shard sandboxes actually send to the model: small, self-contained,
and enough to reason about. The 300 KB observation tensors never leave the disk.

## Notes from building this

- **No Docker.** OpenRA is built from source with the .NET 8 SDK,
  `TARGETPLATFORM=unix-generic`, and runs on the `Null` platform: no GPU, no window.
- The engine is fetched at a pinned M6 commit (`5ce4467` from `dyan009/OpenRA`): engine-side
  match support, gRPC session manager, fair observation. It needs one C# 12 ambiguity fix
  (`SHA1Hash([])` matches both `byte[]` and `string` on SDK 8.0.1xx); `setup.sh` applies it.
  Do **not** fall back to upstream `bleed`: it has no M6 match support, so the daemon cannot
  host two RL agents.
- Do **not** set `SKIP_PROTOC` on x86_64: the checked-in gRPC stubs are stale and the build
  fails on missing protobuf fields. Let `Grpc.Tools` regenerate them.
- The gateway rejects `chat_template_kwargs` with a 503, so `enable_thinking` must stay
  `true` in the match config. Free-tier endpoints also return sporadic 503s, so
  `llm.py` retries three times before it declares a technical abort.
- A strict `technical` abort policy means a flaky provider shows up as `player_error`
  matches. Keeping them in the dataset, rather than filtering them out, is the honest
  choice -- and one of the things the report has to surface.
