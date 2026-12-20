#!/bin/sh
# MHT Camera — MacBook မှာ "အမြဲ run" (auto start) + ကိုယ်ပိုင် domain နဲ့ Cloudflare Tunnel
#
#   ./deploy/setup-mac-tunnel.sh                                 # default: mhtcamera.callmekoko.cv, port 8443
#   ./deploy/setup-mac-tunnel.sh 9443                            # port ပြောင်း
#   ./deploy/setup-mac-tunnel.sh other.example.com               # domain ပြောင်း
#   ./deploy/setup-mac-tunnel.sh --no-awake                      # caffeinate မထည့်
#   ./deploy/setup-mac-tunnel.sh --status
#   ./deploy/setup-mac-tunnel.sh --uninstall
#
# လုပ်ပေးတာ (တစ်ခါပဲ run ရမယ်):
#   1) cloudflared ရှိမရှိ စစ် (မရှိရင် brew install)
#   2) cloudflared tunnel login        (browser ပွင့်လာ → Cloudflare account ရွေး → domain authorize)
#   3) tunnel "mhtcam" (သို့ mhtcam-mac) ဖန်တီး — ဒီ Mac မှာ credentials ရှိပြီးသားဆို ပြန်သုံး
#   4) mhtcamera.callmekoko.cv → tunnel DNS route (--overwrite-dns: VPS tunnel ကနေ ဒီ Mac ကို ရွှေ့)
#   5) ~/.cloudflared/config.yml ရေး (ingress → https://127.0.0.1:PORT, noTLSVerify)
#   6) launchd (LaunchAgents) ၃ ခု တင်:
#        local.mhtcam.server  → Terminal window ထဲမှာ owncam_server.py စ (Local Network permission အတွက်)
#        local.mhtcam.tunnel  → cloudflared tunnel run mhtcam
#        local.mhtcam.awake   → caffeinate (Mac အိပ်မသွားအောင်)
#   7) ဖုန်း/အပြင် ကနေ ဝင်ရန် URL + admin password ကို ပြ
#
# တံခါးခံတာ = Firebase Google login (firebase.json ထဲက admin Gmail စာရင်း)။
# Cloudflare Access/OTP မလိုပါ — tunnel က ပို့ပေးတာပဲ၊ ဝင်ခွင့်ကို admin Gmail က စစ်တယ်။
# အဲ့ဒါကြောင့် Firebase Console → Authentication → Settings → Authorized domains မှာ
# domain ကို ထည့်ထားဖို့ လိုတယ် (မထည့်ရင် Google popup auth/unauthorized-domain ဖြစ်မယ်)။
#
# ရပ်ရန်:  ./deploy/setup-mac-tunnel.sh --uninstall

set -e

AGENTS="$HOME/Library/LaunchAgents"
CFDIR="$HOME/.cloudflared"
TUNNEL="mhtcam"
DOMAIN=""
PORT="8443"
AWAKE=1
MODE="setup"

say() { printf '%s\n' "$*"; }

# ---------- args ----------
for a in "$@"; do
  case "$a" in
    --status)     MODE="status" ;;
    --uninstall)  MODE="uninstall" ;;
    --no-awake)   AWAKE=0 ;;
    --access)     ACCESS_NEXT=1 ;;   # deprecated — Firebase Gmail က ပဲ ခံတယ်
    -h|--help)    sed -n '2,30p' "$0"; exit 0 ;;
    *)
      if [ "${ACCESS_NEXT:-0}" = "1" ]; then ACCESS_NEXT=0; say "· --access ကို မသုံးတော့ပါ — Firebase admin Gmail ကပဲ တံခါးခံတယ်"
      elif [ -z "$(printf '%s' "$a" | tr -d '0-9')" ]; then PORT="$a"   # ဂဏန်းသက်သက် = port
      elif [ -z "$DOMAIN" ]; then DOMAIN="$a"
      else say "✗ နားမလည်တဲ့ argument: $a"; exit 1
      fi ;;
  esac
done

if [ "$(uname)" != "Darwin" ]; then
  say "✗ ဒီ script က macOS (launchd) အတွက်ပါ။ Linux/VPS ဆိုရင် deploy/README-remote.md ကို ကြည့်ပါ။"
  exit 1
fi

# ---------- status ----------
if [ "$MODE" = "status" ]; then
  say "── launchd ──"
  for L in local.mhtcam.server local.mhtcam.tunnel local.mhtcam.awake; do
    LINE="$(launchctl list 2>/dev/null | awk -v l="$L" '$3==l {print $1" "$2}')"
    if [ -n "$LINE" ]; then
      say "  ✓ $L : pid/exit = $LINE"
    else
      say "  ✗ $L : loaded မဟုတ်"
    fi
  done
  if pgrep -f "owncam_server.py --port" >/dev/null 2>&1; then
    say "  ✓ server : Terminal window ထဲမှာ run နေသည် (pid $(pgrep -f 'owncam_server.py --port' | tr '\n' ' '))"
  else
    say "  ✗ server : မရှိ — Terminal window ပိတ်သွားသလား · deploy/run-server.command ကို run ပါ"
  fi
  say ""
  say "── processes ──"
  pgrep -fl "owncam_server.py" || say "  (server မရှိ)"
  pgrep -fl "cloudflared tunnel run" || say "  (tunnel မရှိ)"
  pgrep -fl "caffeinate -i" || say "  (caffeinate မရှိ)"
  say ""
  say "── local check ──"
  CODE="$(curl -sk -o /dev/null -w '%{http_code}' "https://127.0.0.1:${PORT}/login" 2>/dev/null || true)"
  if [ -n "$CODE" ] && [ "$CODE" != "000" ]; then
    say "  ✓ HTTP $CODE → https://127.0.0.1:${PORT}/login"
  else
    say "  ✗ server မဖြေပါ — log: tail -20 /tmp/mhtcam-server.log"
  fi
  say ""
  say "── log (နောက်ဆုံး ၅ ကြောင်း) ──"
  say "[server] $(tail -5 /tmp/mhtcam-server.log 2>/dev/null | tr '\n' '|')"
  say "[tunnel] $(tail -5 /tmp/mhtcam-tunnel.log 2>/dev/null | tr '\n' '|')"
  exit 0
fi

# ---------- uninstall ----------
if [ "$MODE" = "uninstall" ]; then
  for L in local.mhtcam.server local.mhtcam.tunnel local.mhtcam.awake; do
    launchctl unload "$AGENTS/$L.plist" 2>/dev/null || true
    rm -f "$AGENTS/$L.plist"
    say "✓ removed $L"
  done
  pkill -f "owncam_server.py --port" 2>/dev/null || true
  pkill -f "sh .*run-server\.command$" 2>/dev/null || true
  say "✓ tunnel/DNS/config (~/.cloudflared) ကို မဖျက်ထားပါ — ပြန်သုံးလိုရတယ်"
  exit 0
fi

[ -n "$DOMAIN" ] || DOMAIN="mhtcamera.callmekoko.cv"   # default domain

DIR="$(cd "$(dirname "$0")/.." && pwd)"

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
tunnel_id() {   # $1 = tunnel name → id (empty if not found)
  cloudflared tunnel list --output json 2>/dev/null | python3 -c '
import json,sys
name=sys.argv[1]
try: items=json.load(sys.stdin) or []
except Exception: items=[]
for t in items:
    if t.get("name")==name:
        print(t.get("id","")); break
' "$1" 2>/dev/null || true
}

TID=""
# ၁) ဒီ Mac မှာ credentials ရှိပြီးသား tunnel ရှိလား
for NAME in mhtcam mhtcam-mac; do
  CAND="$(tunnel_id "$NAME")"
  if [ -n "$CAND" ] && [ -f "$CFDIR/$CAND.json" ]; then
    TUNNEL="$NAME"; TID="$CAND"; break
  fi
done

# ၂) မရှိရင် အသစ်ဖန်တီး — account ထဲမှာ နာမည်တူ (ဥပမာ VPS က mhtcam) ရှိနေရင် mhtcam-mac သုံး
if [ -z "$TID" ]; then
  NAME="mhtcam"
  N=1
  while [ -n "$(tunnel_id "$NAME")" ]; do
    if [ "$N" -eq 1 ]; then NAME="mhtcam-mac"; else NAME="mhtcam-mac-$N"; fi
    N=$((N+1))
    if [ "$N" -gt 9 ]; then say "✗ tunnel နာမည် ရှာမရပါ"; exit 1; fi
  done
  say "▶ tunnel \"$NAME\" ဖန်တီးနေသည်…"
  cloudflared tunnel create "$NAME" >/dev/null
  TUNNEL="$NAME"
  TID="$(tunnel_id "$NAME")"
fi
[ -n "$TID" ] || { say "✗ tunnel id မရပါ"; exit 1; }
say "✓ tunnel: $TUNNEL ($TID)"

# ---------- 4) DNS ----------
say "▶ DNS route: $DOMAIN → $TUNNEL"
if cloudflared tunnel route dns --overwrite-dns "$TUNNEL" "$DOMAIN" >/dev/null 2>&1; then
  say "✓ DNS: $DOMAIN → $TID.cfargotunnel.com"
else
  say "  ⚠ DNS route မရပါ — Cloudflare dashboard → DNS → Records မှာ"
  say "     $DOMAIN  CNAME  $TID.cfargotunnel.com  (Proxied) ကို ကိုယ်တိုင်ထည့်ပါ"
fi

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
      # MJPEG /live က long-lived — proxy က ဖြတ်မချအောင်
      keepAliveTimeout: 90s
      keepAliveConnections: 16
  - service: http_status:404
EOF
say "✓ config: $CFDIR/config.yml"

# ---------- 5b) server launcher (Terminal window — Local Network permission) ----------
# macOS 15+ မှာ launchd agent (python3) ကို Local Network permission မပေးလို့
# WiFi scan က device 0 ခု ဖြစ်နေတယ်။ Terminal ကနေ run ရင်တော့ permission ရတယ် —
# ဒါကြောင့် server ကို Terminal window ထဲမှာ run အောင် .command ဖိုင် ဖန်တီးတယ်။
cat > "$DIR/deploy/run-server.command" <<EOF
#!/bin/sh
# MHT Camera server — Terminal ထဲမှာ run (Local Network permission အတွက်)
# ဒီ window ကို မပိတ်ပါနဲ့ — Cmd+M နဲ့ minimize ထားလို့ရ
cd "$DIR" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:\$PATH"
printf '\033]0;MHT Camera server\007'
PORT="$PORT"
LOG=/tmp/mhtcam-server.log
if lsof -nP -iTCP:\$PORT -sTCP:LISTEN >/dev/null 2>&1; then
  echo "port \$PORT မှာ server run နေပြီ — ဒီ window ပိတ်လို့ရ"
  exit 0
fi
echo "MHT Camera server — ဒီ window ကို မပိတ်ပါနဲ့ (minimize ထားလို့ရ)"
echo "log: \$LOG"
while true; do
  echo "[\$(date '+%H:%M:%S')] server စတင်နေသည်…"
  python3 -u owncam_server.py --port "\$PORT" --bind 127.0.0.1 --public-ip "$DOMAIN" --public-port 443 >> "\$LOG" 2>&1
  echo "[\$(date '+%H:%M:%S')] server ရပ်သွား — 3 စက္ကန့်နေပြီး ပြန်စမယ်"
  sleep 3
done
EOF
chmod +x "$DIR/deploy/run-server.command"
say "✓ server launcher: deploy/run-server.command (Terminal ထဲမှာ run)"

# ---------- 6) launchd plists ----------
cat > "$AGENTS/local.mhtcam.server.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.mhtcam.server</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/open</string>
    <string>-a</string>
    <string>Terminal</string>
    <string>$DIR/deploy/run-server.command</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
  <key>ThrottleInterval</key><integer>5</integer>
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
    <string>--config</string><string>$CFDIR/config.yml</string>
    <string>--no-autoupdate</string>
    <string>run</string>
    <string>$TUNNEL</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>/tmp/mhtcam-tunnel.log</string>
  <key>StandardErrorPath</key><string>/tmp/mhtcam-tunnel.log</string>
</dict>
</plist>
EOF
say "✓ launchd: local.mhtcam.server + local.mhtcam.tunnel"

# ---------- 6b) caffeinate (Mac အိပ်မသွားအောင်) ----------
if [ "$AWAKE" = "1" ]; then
  cat > "$AGENTS/local.mhtcam.awake.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.mhtcam.awake</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>-m</string>
    <string>-s</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/mhtcam-awake.log</string>
  <key>StandardErrorPath</key><string>/tmp/mhtcam-awake.log</string>
</dict>
</plist>
EOF
  say "✓ launchd: local.mhtcam.awake (caffeinate — အိပ်မသွား)"
else
  launchctl unload "$AGENTS/local.mhtcam.awake.plist" 2>/dev/null || true
  rm -f "$AGENTS/local.mhtcam.awake.plist"
  say "· caffeinate မထည့်ပါ (--no-awake) — Mac အိပ်ရင် stream ရပ်မယ်"
fi

# ---------- 6c) Firebase Google login (admin Gmail) ----------
say ""
say "▶ တံခါးခံ — Firebase Google login (admin Gmail)"
FBJSON="$DIR/firebase.json"
if [ -f "$FBJSON" ]; then
  ADMINS="$(python3 -c '
import json,sys
try:
    d=json.load(open(sys.argv[1]))
    print(", ".join(d.get("admins") or []))
except Exception: print("")
' "$FBJSON" 2>/dev/null || true)"
  if [ -n "$ADMINS" ]; then
    say "  ✓ admin Gmail : $ADMINS"
  else
    say "  ⚠ firebase.json ထဲမှာ \"admins\" မရှိပါ — [\"you@gmail.com\"] ထည့်ပါ"
  fi
else
  say "  ⚠ firebase.json မရှိပါ — Google login ပိတ်နေမယ် (admin password ပဲ ရမယ်)"
  say "     firebase.json ကို project root မှာ ထားပါ (apiKey / authDomain / projectId / appId / admins)"
fi
say ""
say "  ⚠ Firebase Console → Authentication → Settings → Authorized domains"
say "     မှာ \"$DOMAIN\" ထည့်ထားပါ (မထည့်ရင် Google popup: auth/unauthorized-domain)"
say "  • ဖုန်း/PC က URL ဖွင့် → \"Google နဲ့ ဝင်မယ်\" → admin Gmail ရွေး → viewer"
say "  • စာရင်းမပါတဲ့ Gmail ဆိုရင် \"ခွင့်မပြုထားပါ\" ဆိုပြီး ငြင်းမယ်"

# ---------- 7) load ----------
launchctl unload "$AGENTS/local.mhtcam.server.plist" 2>/dev/null || true
launchctl unload "$AGENTS/local.mhtcam.tunnel.plist" 2>/dev/null || true
if [ "$AWAKE" = "1" ]; then
  launchctl unload "$AGENTS/local.mhtcam.awake.plist" 2>/dev/null || true
fi
# server ဟောင်း / Terminal loop ဟောင်း ရှိရင် ရပ် (port လွတ်အောင်)
pkill -f "owncam_server.py --port" 2>/dev/null || true
pkill -f "sh .*run-server\.command$" 2>/dev/null || true
sleep 1
launchctl load -w "$AGENTS/local.mhtcam.server.plist"
if [ "$AWAKE" = "1" ]; then
  launchctl load -w "$AGENTS/local.mhtcam.awake.plist"
fi
sleep 3
launchctl load -w "$AGENTS/local.mhtcam.tunnel.plist"
sleep 3

say ""
say "────────────────────────────────────────────────────────────"
if curl -sk -o /dev/null "https://127.0.0.1:$PORT/login"; then
  say "✓ server run နေပြီ: https://127.0.0.1:$PORT/viewer"
  ACFG="$(curl -sk "https://127.0.0.1:$PORT/auth/config" 2>/dev/null || true)"
  case "$ACFG" in
    *'"enabled": true'*|*'"enabled":true'*) say "✓ Google login: ON (admin Gmail နဲ့ ဝင်နိုင်ပြီ)" ;;
    *'"enabled": false'*|*'"enabled":false'*) say "⚠ Google login: OFF — firebase.json ရှိမရှိ စစ်ပါ" ;;
  esac
else
  say "… server နဲ့ မချိတ်ရသေးပါ — log: tail -f /tmp/mhtcam-server.log"
fi
PASS=""
[ -f "$DIR/certs/admin.pass" ] && PASS="$(cat "$DIR/certs/admin.pass")"
say ""
say "  အပြင်ကနေ ဝင်ရန် : https://$DOMAIN/viewer"
say "  login            : \"Google နဲ့ ဝင်မယ်\" (admin Gmail) — password fallback: ${PASS:-<certs/admin.pass ကြည့်ပါ>}"
say ""
say "  • ဖုန်း/4G ကနေ အဲ့ URL ဖွင့် → login → 📷 WiFi CCTV → WiFi စကင်မယ်"
say "  • MacBook က အိမ် WiFi (camera တွေရှိတဲ့ WiFi) ပေါ် ချိတ်ထားရမယ်"
say "  • server က \"MHT Camera server\" Terminal window ထဲမှာ run — မပိတ်ပါနဲ့ (Cmd+M နဲ့ minimize ထားလို့ရ)"
say "  • Mac အိပ်မသွားအောင် caffeinate (local.mhtcam.awake) တင်ထားပြီ"
say "    ဖုံး (lid) ပိတ်ထားရင်တော့ အိပ်နိုင်တယ် — ဖုံးဖွင့်ထားပါ / power ချိတ်ထားပါ"
say "  • VPS က tunnel ကို ရပ်ထားလို့ရ (DNS က ဒီ Mac ကို ညွှန်နေပြီ)"
say "  • စစ်ရန်: ./deploy/setup-mac-tunnel.sh --status"
say "  • log: tail -f /tmp/mhtcam-server.log  ·  tail -f /tmp/mhtcam-tunnel.log"
say "────────────────────────────────────────────────────────────"
