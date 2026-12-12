#!/usr/bin/env bash
# Build the OpenRA-RL game server natively on Ubuntu 24.04. No Docker.
# Takes ~5 minutes on 2 cores and needs ~2 GB of disk for the toolchain.
set -euo pipefail

ROOT="${ROOT:-$HOME}"
OPENRA_RL_DIR="${OPENRA_RL_DIR:-$ROOT/openra-rl}"
VENV="${VENV:-$ROOT/venv-openra}"
REPO="${REPO:-https://github.com/dyan009/OpenRA-RL.git}"
BRANCH="${OPENRA_RL_BRANCH:-feature/agent-vs-agent-m6}"

echo "== 1/6 system packages =="
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  git curl ca-certificates make \
  dotnet-sdk-8.0 aspnetcore-runtime-8.0 \
  libsdl2-dev libopenal-dev libfreetype-dev liblua5.1-0-dev \
  xvfb libgl1 libglx-mesa0 libgl1-mesa-dri libegl-mesa0 libvulkan1 mesa-vulkan-drivers \
  libsdl2-2.0-0 libopenal1 libfreetype6 liblua5.1-0 libicu74 procps

echo "== 2/6 source =="
# `main` upstream has no multi-agent code; the M6 branch is the LLM-vs-LLM
# environment with its own pinned OpenRA submodule (engine match support).
if [ ! -d "$OPENRA_RL_DIR/.git" ]; then
  git clone --branch "$BRANCH" --recurse-submodules "$REPO" "$OPENRA_RL_DIR"
fi
cd "$OPENRA_RL_DIR"
git submodule sync --recursive
git submodule update --init --recursive

cd OpenRA
# C# 12 ambiguity: `SHA1Hash([])` matches both byte[] and string on SDK 8.0.1xx.
sed -i 's/CryptoUtil\.SHA1Hash(\[\])/CryptoUtil.SHA1Hash(Array.Empty<byte>())/' OpenRA.Game/Map/Map.cs

echo "== 3/6 build OpenRA (headless, Null platform) =="
# Do NOT set SKIP_PROTOC: the checked-in gRPC stubs are stale, let protoc regenerate.
DOTNET_CLI_TELEMETRY_OPTOUT=1 make TARGETPLATFORM=unix-generic CONFIGURATION=Release
test -f bin/OpenRA.dll && test -f bin/OpenRA.Platforms.Null.dll

echo "== 4/6 python env =="
cd "$OPENRA_RL_DIR"
[ -d "$VENV" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -e .

echo "== 5/6 done =="
echo "start the server with: ./serve.sh"
