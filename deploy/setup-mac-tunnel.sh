#!/bin/sh
# MHT Camera — MacBook မှာ "အမြဲ run" (auto start) + ကိုယ်ပိုင် domain နဲ့ Cloudflare Tunnel
#
#   ./deploy/setup-mac-tunnel.sh cam.example.com                 # port default 8443
#   ./deploy/setup-mac-tunnel.sh cam.example.com 9443
#   ./deploy/setup-mac-tunnel.sh cam.example.com --access you@example.com   # + email OTP (Zero Trust)
#   ./deploy/setup-mac-tunnel.sh cam.example.com --no-awake      # caffeinate မထည့်
#   ./deploy/setup-mac-tunnel.sh --status
#   ./deploy/setup-mac-tunnel.sh --uninstall
#
# လုပ်ပေးတာ (တစ်ခါပဲ run ရမယ်):
#   1) cloudflared ရှိမရှိ စစ် (မရှိရင် brew install)
#   2) cloudflared tunnel login        (browser ပွင့်လာ → Cloudflare account ရွေး → domain authorize)
#   3) tunnel "mhtcam" ဖန်တီး (ရှိပြီးသားဆိုရင် ပြန်သုံး)
#   4) cam.example.com → tunnel DNS route
#   5) ~/.cloudflared/config.yml ရေး (ingress → https://127.0.0.1:PORT, noTLSVerify)
#   6) launchd (LaunchAgents) ၃ ခု တင်:
#        local.mhtcam.server  → owncam_server.py  (boot မှာ အလိုလို စ၊ ပြတ်ရင် ပြန်)
#        local.mhtcam.tunnel  → cloudflared tunnel run mhtcam
#        local.mhtcam.awake   → caffeinate (Mac အိပ်မသွားအောင်)
#   7) ဖုန်း/အပြင် ကနေ ဝင်ရန် URL + admin password ကို ပြ
#
# --access you@example.com ပေးရင် Cloudflare Zero Trust Access app တစ်ခု ဖန်တီးပြီး
# အဲ့ email ကနေ one-time PIN ထည့်မှ ဝင်ခွင့်ပြုမယ် (admin password ရော နှစ်ဆ).
# ဒါအတွက် API token လိုတယ် — https://dash.cloudflare.com/profile/api-tokens
#   template: "Edit Cloudflare Access" (သို့) permission: Access: Apps and Policies → Edit
#   run ရင်: CF_API_TOKEN=xxx ./deploy/setup-mac-tunnel.sh cam.example.com --access you@example.com
#
# ရပ်ရန်:  ./deploy/setup-mac-tunnel.sh --uninstall

set -e

AGENTS="$HOME/Library/LaunchAgents"
CFDIR="$HOME/.cloudflared"
TUNNEL="mhtcam"
DOMAIN=""
PORT="8443"
ACCESS_EMAIL=""
AWAKE=1
MODE="setup"

say() { printf '%s\n' "$*"; }

# ---------- args ----------
for a in "$@"; do
  case "$a" in
    --status)     MODE="status" ;;
    --uninstall)  MODE="uninstall" ;;
    --no-awake)   AWAKE=0 ;;
    --access)     ACCESS_NEXT=1 ;;
    -h|--help)    sed -n '2,30p' "$0"; exit 0 ;;
    *)
      if [ "${ACCESS_NEXT:-0}" = "1" ]; then ACCESS_EMAIL="$a"; ACCESS_NEXT=0
      elif [ -z "$DOMAIN" ]; then DOMAIN="$a"
      elif [ "$PORT" = "8443" ]; then PORT="$a"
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
  say "✓ tunnel/DNS/config (~/.cloudflared) ကို မဖျက်ထားပါ — ပြန်သုံးလိုရတယ်"
  exit 0
fi

[ -n "$DOMAIN" ] || { say "usage: $0 <sub.domain.com> [port] [--access email] [--no-awake]"; exit 1; }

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
      # MJPEG /live က long-lived — proxy က ဖြတ်မချအောင်
      keepAliveTimeout: 90s
      keepAliveConnections: 16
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
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>5</integer>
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

# ---------- 6c) Zero Trust Access (email OTP) ----------
if [ -n "$ACCESS_EMAIL" ]; then
  say ""
  say "▶ Cloudflare Zero Trust Access — $ACCESS_EMAIL ကိုပဲ ဝင်ခွင့်ပြုမယ်"
  if [ -z "${CF_API_TOKEN:-}" ]; then
    say "  ⚠ CF_API_TOKEN မရှိပါ — Access app ကို ကိုယ်တိုင် ဖန်တီးပါ:"
    say "     dash.cloudflare.com → Zero Trust → Access → Applications → Add an application"
    say "     → Self-hosted → domain: $DOMAIN → Policy: Allow · Include → Emails → $ACCESS_EMAIL"
    say "     (Identity provider: One-time PIN က default ဖွင့်ထားပြီးသား)"
  else
    AID="${CF_ACCOUNT_ID:-}"
    if [ -z "$AID" ]; then
      AID="$(curl -sS -H "Authorization: Bearer $CF_API_TOKEN" \
        "https://api.cloudflare.com/client/v4/accounts" | python3 -c '
import json,sys
try:
    d=json.load(sys.stdin)
    r=d.get("result") or []
    print(r[0]["id"] if r else "")
except Exception: print("")
')"
    fi
    if [ -z "$AID" ]; then
      say "  ⚠ account id မရပါ — CF_ACCOUNT_ID=xxx ကို ထည့်ပြီး ပြန်စမ်းပါ"
    else
      python3 - "$AID" "$DOMAIN" "$ACCESS_EMAIL" "$CF_API_TOKEN" <<'PY'
import json, sys, urllib.request, urllib.error

aid, domain, email, token = sys.argv[1:5]
base = "https://api.cloudflare.com/client/v4/accounts/%s/access" % aid
H = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}

def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers=H, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try: return json.load(e)
        except Exception: return {"success": False, "errors": [{"message": "HTTP %s" % e.code}]}

def fail(msg):
    print("  ⚠ " + msg)
    print("     (Access app ကို dashboard မှာ ကိုယ်တိုင် ဖန်တီးနိုင်ပါ — README ကြည့်ပါ)")
    sys.exit(0)

# 1) app ရှိပြီးသားလား
r = call("GET", "/apps")
if not r.get("success"):
    fail("API: " + json.dumps(r.get("errors", []), ensure_ascii=False)[:200])
apps = r.get("result") or []
app = next((a for a in apps if a.get("domain") == domain), None)
if app is None:
    r = call("POST", "/apps", {
        "name": "MHT Camera — %s" % domain,
        "domain": domain,
        "type": "self_hosted",
        "session_duration": "24h",
        "app_launcher_visible": False,
        "auto_redirect_to_identity": True,
    })
    if not r.get("success"):
        fail("app ဖန်တီး၍ မရ: " + json.dumps(r.get("errors", []), ensure_ascii=False)[:200])
    app = r["result"]
    print("  ✓ Access app: %s" % app.get("id"))
else:
    print("  ✓ Access app ရှိပြီးသား: %s" % app.get("id"))

appid = app["id"]

# 2) policy — email allow
r = call("GET", "/apps/%s/policies" % appid)
pols = (r.get("result") or []) if r.get("success") else []
have = any(
    any((i.get("email") or {}).get("email", "").lower() == email.lower() for i in (p.get("include") or []))
    for p in pols
)
if have:
    print("  ✓ policy ရှိပြီးသား (%s)" % email)
else:
    r = call("POST", "/apps/%s/policies" % appid, {
        "name": "Allow %s" % email,
        "decision": "allow",
        "precedence": 1,
        "include": [{"email": {"email": email}}],
    })
    if r.get("success"):
        print("  ✓ policy: allow → %s" % email)
    else:
        fail("policy ဖန်တီး၍ မရ: " + json.dumps(r.get("errors", []), ensure_ascii=False)[:200])
PY
      say "  • ဖုန်းမှာ https://$DOMAIN ဖွင့်ရင် Cloudflare login (email → PIN) ခံမယ်၊ ပြီးမှ admin password"
      say "  • PIN mail မလာရင် Zero Trust → Settings → Authentication → One-time PIN ဖွင့်ထားမထား စစ်ပါ"
    fi
  fi
fi

# ---------- 7) load ----------
launchctl unload "$AGENTS/local.mhtcam.server.plist" 2>/dev/null || true
launchctl unload "$AGENTS/local.mhtcam.tunnel.plist" 2>/dev/null || true
if [ "$AWAKE" = "1" ]; then
  launchctl unload "$AGENTS/local.mhtcam.awake.plist" 2>/dev/null || true
fi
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
say "  • Mac အိပ်မသွားအောင် caffeinate (local.mhtcam.awake) တင်ထားပြီ"
say "    ဖုံး (lid) ပိတ်ထားရင်တော့ အိပ်နိုင်တယ် — ဖုံးဖွင့်ထားပါ / power ချိတ်ထားပါ"
say "  • စစ်ရန်: ./deploy/setup-mac-tunnel.sh --status"
say "  • log: tail -f /tmp/mhtcam-server.log  ·  tail -f /tmp/mhtcam-tunnel.log"
say "────────────────────────────────────────────────────────────"
