#!/bin/sh
# MHT Camera — တစ်ခလုတ် စတင်ရန် (macOS / Linux)
#
#   ./start.sh                       # default: port 8443
#   ./start.sh --port 9443           # option တွေ ဆက်ပေးလို့ရ (owncam_server.py --help ကြည့်)
#
# လုပ်ပေးတာ: python3 / ffmpeg ရှိမရှိ စစ် → server ကို ဒီ folder ထဲကနေ run → URL တွေ ပြ

set -e
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "✗ python3 မတွေ့ပါ — https://www.python.org/downloads/ ကနေ install လုပ်ပါ"
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "⚠ ffmpeg မတွေ့ပါ — IP camera stream ဖွင့်ဖို့ လိုတယ်"
  echo "   macOS : brew install ffmpeg"
  echo "   Ubuntu: sudo apt install ffmpeg"
  echo "   (ffmpeg မရှိလည်း server က run မယ် — ဖုန်း camera ကတော့ ရတယ်)"
  echo
fi

echo "▶ MHT Camera စတင်နေသည်… (ရပ်ရန် Ctrl+C)"
exec python3 owncam_server.py "$@"
