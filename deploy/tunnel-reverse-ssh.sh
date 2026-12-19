#!/bin/sh
# Mac (သို့) Linux ဘက်ကနေ VPS ဆီ reverse SSH tunnel ဖွင့်တဲ့ script
#
#   ./tunnel-reverse-ssh.sh user@VPS_IP [remote_port] [local_port]
#
# ဒါဆို VPS ရဲ့ 127.0.0.1:8443 က ကိုယ့် Mac ရဲ့ 127.0.0.1:8443 (owncam server) ဆီ ရောက်မယ်။
# VPS ပေါ်မှာ Caddy/nginx က 443 → 127.0.0.1:8443 proxy လုပ်ထားရမယ် (deploy/Caddyfile ကြည့်)။
#
# လိုအပ်ချက်: SSH key login (password မဟုတ်) — ssh-copy-id user@VPS_IP

set -e
VPS="${1:?usage: $0 user@VPS_IP [remote_port] [local_port]}"
RPORT="${2:-8443}"
LPORT="${3:-8443}"

if command -v autossh >/dev/null 2>&1; then
  echo "autossh → $VPS  (VPS:$RPORT → local:$LPORT)"
  exec autossh -M 0 -N \
    -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -o ExitOnForwardFailure=yes \
    -R "127.0.0.1:$RPORT:127.0.0.1:$LPORT" "$VPS"
fi

echo "autossh မရှိ — ssh loop နဲ့ ချိတ်မယ် (brew install autossh လုပ်ထားရင် ပိုကောင်း)"
while true; do
  ssh -N \
    -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -o ExitOnForwardFailure=yes \
    -R "127.0.0.1:$RPORT:127.0.0.1:$LPORT" "$VPS" || true
  echo "tunnel ပြတ်သွား — 5s နောက် ပြန်ချိတ်မယ်"
  sleep 5
done
