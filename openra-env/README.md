# openra-env — vendored LLM-vs-LLM environment

Python side of the agent-vs-agent environment used to run the matches. Copied from
[`dyan009/OpenRA-RL`](https://github.com/dyan009/OpenRA-RL), branch
`feature/agent-vs-agent-m6` (upstream commit `91c0317`), plus the retry/`reasoning_content`
change that is committed in this repository.

Only the `openra_env` Python package is vendored here; the OpenRA engine lives in the
`OpenRA/` checkout that [`../janitor/setup.sh`](../janitor/setup.sh) builds from the pinned
M6 engine commit.

License: GPL-3.0, see [`LICENSE`](LICENSE). The upstream README is kept as
[`UPSTREAM-README.md`](UPSTREAM-README.md).
