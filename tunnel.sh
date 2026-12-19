#!/bin/sh
# MHT Camera — ဒီ Mac ပေါ်က server ကို internet ပေါ် ခဏတင် ဖွင့်ပေး (site ကနေ စမ်းရန်)
#
#   ./tunnel.sh            # default port 8443
#   ./tunnel.sh 9443
#
# လုပ်ပေးတာ: server ရှိမရှိ စစ် → cloudflared quick tunnel → https://…trycloudflare.com URL
# အဲ့ URL ကို ဖုန်း (4G) မှာ ဖွင့် → login → WiFi စကင်မယ် / camera wall အားလုံး စမ်းလို့ရ
# (server က ဒီ Mac ပေါ်မှာ run နေတာမို့ WiFi ပေါ်က camera တွေကို မြင်တယ်)
#
# သတိ: server က HTTPS (self-signed) ဖြစ်လို့ https:// + --no-tls-verify နဲ့ ချိတ်ရတယ်
# ရပ်ရန်: Ctrl+C  (URL က ချက်ချင်း ပျက်မယ်)

set -e
PORT="${1:-8443}"
cd "$(dirname "$0")"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "✗ cloudflared မရှိပါ — install လုပ်ပါ:  brew install cloudflared"
  exit 1
fi

if ! curl -sk -o /dev/null "https://127.0.0.1:$PORT/login"; then
  echo "✗ https://127.0.0.1:$PORT မှာ server မရှိပါ — အရင် ./start.sh ကို run ပါ (သို့) port မှန် ပေးပါ"
  exit 1
fi

echo "▶ tunnel ဖွင့်နေသည်… အောက်က https://….trycloudflare.com URL ကို ကူးယူပါ"
exec cloudflared tunnel --url "https://127.0.0.1:$PORT" --no-tls-verify
