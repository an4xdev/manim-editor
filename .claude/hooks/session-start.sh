#!/bin/bash
# Cloud sessions: system packages for manimpango (cairo, pango), ffmpeg and Qt offscreen, then
# the environment, so `uv run studio-mcp`, the tests and the renders work.
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

PACKAGES="ffmpeg libcairo2-dev libpango1.0-dev pkg-config libegl1 libxkbcommon-x11-0"
SUDO=""
if [ "$(id -u)" != "0" ]; then
  SUDO="sudo"
fi
missing=""
for p in $PACKAGES; do
  dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p"
done
if [ -n "$missing" ]; then
  export DEBIAN_FRONTEND=noninteractive
  $SUDO apt-get install -y -q $missing >/dev/null 2>&1 || {
    $SUDO apt-get update -q >/dev/null
    $SUDO apt-get install -y -q $missing >/dev/null
  }
fi

cd "$CLAUDE_PROJECT_DIR"
uv sync --quiet
echo 'export QT_QPA_PLATFORM=offscreen' >> "${CLAUDE_ENV_FILE:-/dev/null}"
