#!/usr/bin/env bash
# Build the OpenRA-RL game server natively on Ubuntu 24.04. No Docker.
# Takes ~5 minutes on 2 cores and needs ~2 GB of disk for the toolchain.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${ROOT:-$HOME}"
OPENRA_RL_DIR="${OPENRA_RL_DIR:-$ROOT/openra-rl}"
VENV="${VENV:-$ROOT/venv-openra}"
ENV_SRC="${ENV_SRC:-$HERE/openra-env}"
ENGINE_REPO="${ENGINE_REPO:-https://github.com/dyan009/OpenRA.git}"
ENGINE_COMMIT="${OPENRA_ENGINE_COMMIT:-5ce44672e3afb240ba609162c30c314666f943a1}"

echo "== 1/6 system packages =="
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  git curl ca-certificates make \
  dotnet-sdk-8.0 aspnetcore-runtime-8.0 \
  libsdl2-dev libopenal-dev libfreetype-dev liblua5.1-0-dev \
  xvfb libgl1 libglx-mesa0 libgl1-mesa-dri libegl-mesa0 libvulkan1 mesa-vulkan-drivers \
  libsdl2-2.0-0 libopenal1 libfreetype6 liblua5.1-0 libicu74 procps

echo "== 2/6 source =="
# The Python side of the environment is vendored in this repo (openra-env/),
# so a fresh box needs no second GitHub checkout.
if [ ! -d "$OPENRA_RL_DIR/openra_env/multi_agent" ]; then
  mkdir -p "$OPENRA_RL_DIR"
  cp -a "$ENV_SRC/." "$OPENRA_RL_DIR/"
fi

# Engine: the M6 branch of our OpenRA fork (multi-session gRPC, fair observation).
# Shallow-fetch the exact commit; the full history is ~236 MB and not needed.
if [ ! -d "$OPENRA_RL_DIR/OpenRA/.git" ]; then
  mkdir -p "$OPENRA_RL_DIR/OpenRA"
  git -C "$OPENRA_RL_DIR/OpenRA" init -q
fi
git -C "$OPENRA_RL_DIR/OpenRA" fetch -q --depth 1 "$ENGINE_REPO" "$ENGINE_COMMIT"
git -C "$OPENRA_RL_DIR/OpenRA" checkout -q --detach FETCH_HEAD

cd "$OPENRA_RL_DIR/OpenRA"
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
