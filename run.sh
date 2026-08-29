#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[ -x bin/yt-dlp ] || { echo "rode ./setup.sh primeiro"; exit 1; }
exec python3 server.py "$@"
