#!/bin/sh
# MHT Cam — one-command start (macOS / Linux)
#
#   ./start.sh                    # HTTPS on :8443
#   ./start.sh --http             # plain HTTP
#   ./start.sh --port 9000        # any option from: python3 mhtcam.py --help

set -e
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "✗ python3 မတွေ့ပါ — https://www.python.org/downloads/ ကနေ install လုပ်ပါ"
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "⚠ ffmpeg မတွေ့ပါ — IP camera stream ဖွင့်ဖို့ လိုတယ် (brew install ffmpeg / sudo apt install ffmpeg)"
  echo
fi

exec python3 mhtcam.py "$@"
