#!/usr/bin/env bash
# Prepare a development environment for people and coding agents.
set -euo pipefail

cd "$(dirname "$0")/.."
command -v uv >/dev/null || python3 -m pip install --user uv
export PATH="$PATH:$HOME/.local/bin"
uv sync --dev --locked
