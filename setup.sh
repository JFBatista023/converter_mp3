#!/usr/bin/env bash
# Baixa a versao mais recente do yt-dlp para bin/ e confere o ffmpeg.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bin downloads

echo "-> baixando yt-dlp mais recente..."
curl -fsSL -o bin/yt-dlp https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux
chmod +x bin/yt-dlp
echo "   yt-dlp $(bin/yt-dlp --version)"

if command -v ffmpeg >/dev/null; then
  echo "   ffmpeg $(ffmpeg -version | head -1 | cut -d' ' -f3)"
else
  echo "!! ffmpeg nao encontrado. Instale com: sudo apt install ffmpeg"
  exit 1
fi
echo "pronto. rode ./run.sh"
