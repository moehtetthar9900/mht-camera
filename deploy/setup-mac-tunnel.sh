#!/bin/sh
# MHT Camera — MacBook မှာ "အမြဲ run" (auto start) + ကိုယ်ပိုင် domain နဲ့ Cloudflare Tunnel
#
#   ./deploy/setup-mac-tunnel.sh cam.example.com          # port default 8443
#   ./deploy/setup-mac-tunnel.sh cam.example.com 9443
#
# လုပ်ပေးတာ (တစ်ခါပဲ run ရမယ်):
#   1) cloudflared ရှိမရှိ စစ် (မရှိရင် brew install)
#   2) cloudflared tunnel login        (browser ပွင့်လာ → Cloudflare account ရွေး → domain authorize)
#   3) tunnel "mhtcam" ဖန်တီး (ရှိပြီးသားဆိုရင် ပြန်သုံး)
#   4) cam.example.com → tunnel DNS route
#   5) ~/.cloudflared/config.yml ရေး (ingress → https://127.0.0.1:PORT, noTLSVerify)
#   6) launchd (LaunchAgents) နှစ်ခု တင်:
#        local.mhtcam.server  → owncam_server.py  (boot မှာ အလိုလို စ၊ ပြတ်ရင် ပြန်)
#        local.mhtcam.tunnel  → cloudflared tunnel run mhtcam
#   7) ဖုန်း/အပြင် ကနေ ဝင်ရန် URL + admin password ကို ပြ
#
# ရပ်ရန်:
#   launchctl unload ~/Library/LaunchAgents/local.mhtcam.server.plist
#   launchctl unload ~/Library/LaunchAgents/local.mhtcam.tunnel.plist

set -e

DOMAIN="${1:?usage: $0 <sub.domain.com> [port]}"
PORT="${2:-8443}"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"
CFDIR="$HOME/.cloudflared"
TUNNEL="mhtcam"

say() { printf '%s\n' "$*"; }

if [ "$(uname)" != "Darwin" ]; then
  say "✗ ဒီ script က macOS (launchd) အတွက်ပါ။ Linux/VPS ဆိုရင် deploy/README-remote.md ကို ကြည့်ပါ။"
  exit 1
fi

# ---------- 1) cloudflared ----------
if ! command -v cloudflared >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    say "▶ cloudflared မရှိသေးပါ — brew install cloudflared လုပ်နေသည်…"
    brew install cloudflared
  else
    say "✗ cloudflared မရှိပါ — https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/ ကနေ install လုပ်ပါ"
    exit 1
  fi
fi
CFBIN="$(command -v cloudflared)"
say "✓ cloudflared: $CFBIN ($(cloudflared --version 2>/dev/null | head -1))"

# ---------- 2) login ----------
mkdir -p "$CFDIR" "$AGENTS"
if [ ! -f "$CFDIR/cert.pem" ]; then
  say "▶ Cloudflare login — browser ပွင့်လာမယ်၊ domain ကို ရွေးပြီး Authorize နှိပ်ပါ…"
  cloudflared tunnel login
else
  say "✓ Cloudflare login ရှိပြီးသား (cert.pem)"
fi

# ---------- 3) tunnel ----------
TID="$(cloudflared tunnel list --output json 2>/dev/null | python3 -c '
import json,sys
try: items=json.load(sys.stdin) or []
except Exception: items=[]
for t in items:
    if t.get("name")=="'"$TUNNEL"'":
        print(t.get("id","")); break
' 2>/dev/null || true)"

if [ -z "$TID" ]; then
  say "▶ tunnel \"$TUNNEL\" ဖန်တီးနေသည်…"
  cloudflared tunnel create "$TUNNEL" >/dev/null
  TID="$(cloudflared tunnel list --output json | python3 -c '
import json,sys
for t in json.load(sys.stdin):
    if t.get("name")=="'"$TUNNEL"'":
        print(t.get("id","")); break
')"
fi
[ -n "$TID" ] || { say "✗ tunnel id မရပါ"; exit 1; }
say "✓ tunnel: $TUNNEL ($TID)"

# ---------- 4) DNS ----------
say "▶ DNS route: $DOMAIN → $TUNNEL"
cloudflared tunnel route dns "$TUNNEL" "$DOMAIN" >/dev/null 2>&1 || \
  say "  (route ရှိပြီးသား ဖြစ်နိုင် — ဆက်သွားမယ်)"

# ---------- 5) config.yml ----------
cat > "$CFDIR/config.yml" <<EOF
# MHT Camera — cloudflared config (setup-mac-tunnel.sh က ရေးထားတာ)
tunnel: $TID
credentials-file: $CFDIR/$TID.json

ingress:
  - hostname: $DOMAIN
    service: https://127.0.0.1:$PORT
    originRequest:
      noTLSVerify: true
      connectTimeout: 30s
  - service: http_status:404
EOF
say "✓ config: $CFDIR/config.yml"

# ---------- 6) launchd plists ----------
cat > "$AGENTS/local.mhtcam.server.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.mhtcam.server</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/env</string>
    <string>python3</string>
    <string>$DIR/owncam_server.py</string>
    <string>--port</string><string>$PORT</string>
    <string>--bind</string><string>127.0.0.1</string>
    <string>--public-ip</string><string>$DOMAIN</string>
    <string>--public-port</string><string>443</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/mhtcam-server.log</string>
  <key>StandardErrorPath</key><string>/tmp/mhtcam-server.log</string>
</dict>
</plist>
EOF

cat > "$AGENTS/local.mhtcam.tunnel.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.mhtcam.tunnel</string>
  <key>ProgramArguments</key>
  <array>
    <string>$CFBIN</string>
    <string>tunnel</string>
    <string>run</string>
    <string>$TUNNEL</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/mhtcam-tunnel.log</string>
  <key>StandardErrorPath</key><string>/tmp/mhtcam-tunnel.log</string>
</dict>
</plist>
EOF
say "✓ launchd: local.mhtcam.server + local.mhtcam.tunnel"

# ---------- 7) load ----------
launchctl unload "$AGENTS/local.mhtcam.server.plist" 2>/dev/null || true
launchctl unload "$AGENTS/local.mhtcam.tunnel.plist" 2>/dev/null || true
sleep 1
launchctl load -w "$AGENTS/local.mhtcam.server.plist"
sleep 3
launchctl load -w "$AGENTS/local.mhtcam.tunnel.plist"
sleep 3

say ""
say "────────────────────────────────────────────────────────────"
if curl -sk -o /dev/null "https://127.0.0.1:$PORT/login"; then
  say "✓ server run နေပြီ: https://127.0.0.1:$PORT/viewer"
else
  say "… server နဲ့ မချိတ်ရသေးပါ — log: tail -f /tmp/mhtcam-server.log"
fi
PASS=""
[ -f "$DIR/certs/admin.pass" ] && PASS="$(cat "$DIR/certs/admin.pass")"
say ""
say "  အပြင်ကနေ ဝင်ရန် : https://$DOMAIN/viewer"
say "  admin password   : ${PASS:-<certs/admin.pass ကြည့်ပါ>}"
say ""
say "  • ဖုန်း/4G ကနေ အဲ့ URL ဖွင့် → login → 📷 WiFi CCTV → WiFi စကင်မယ်"
say "  • MacBook က အိမ် WiFi (camera တွေရှိတဲ့ WiFi) ပေါ် ချိတ်ထားရမယ်"
say "  • Mac အိပ်မသွားအောင်: System Settings → Battery → Options →"
say "    'Prevent automatic sleeping when display is turned off' ဖွင့်ပါ (သို့) sudo pmset -c sleep 0"
say "  • log: tail -f /tmp/mhtcam-server.log  ·  tail -f /tmp/mhtcam-tunnel.log"
say "────────────────────────────────────────────────────────────"
