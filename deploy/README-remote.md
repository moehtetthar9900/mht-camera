# အိမ်အပြင်ကနေ ကြည့်ချင်ရင် — Remote access (VPS / Cloudflare / Tailscale)

CCTV တွေက ကိုယ့် WiFi ပေါ်မှာ ရှိတယ်။ `owncam_server.py` က အဲ့ WiFi ပေါ်က camera တွေကို  
ဖတ်ပြီး browser နဲ့ ကြည့်လို့ရအောင် လုပ်ပေးတယ်။ **အိမ်အပြင်က ဖုန်း/လက်ပ်တော့ပ်ကနေ ကြည့်ချင်ရင်**  
server ရှိတဲ့ Mac ဆီ internet ကနေ ရောက်နိုင်ရမယ်။ ရွေးစရာ ၃ ခု ရှိတယ် —

| နည်းလမ်း                         | VPS လိုလား | ဒိုမိန်း လိုလား                     | အခက်အခဲ | ဘယ်သူ့အတွက်                                    |
| -------------------------------- | ---------- | ----------------------------------- | ------- | ---------------------------------------------- |
| **၁။ Cloudflare Tunnel**         | မလို       | မလို (free `*.trycloudflare.com` ရ) | ★       | အများဆုံးသူ — အလွယ်ဆုံး၊ အခမဲ့                 |
| **၂။ VPS + reverse SSH + Caddy** | လို        | လို                                 | ★★★     | ကိုယ်ပိုင် ဒိုမိန်း/ဆာဗာ ရှိပြီးသား            |
| **၃။ Tailscale**                 | မလို       | မလို                                | ★★      | ကိုယ့်ဖုန်းတွေမှာ app တစ်ခု ထည့်ရတာ ခံနိုင်ရင် |

ဘယ်နည်းလမ်းမဆို **login (admin password / Google 2FA) ကို မဖွင့်မချင်း viewer မရပါ**။  
ဒါပေမယ့် public ပေါ် တင်မယ်ဆိုရင် အောက်က "လုံခြုံရေး" ကို မဖြစ်မနေ လုပ်ပါ။

---

## ၁။ Cloudflare Tunnel — အလွယ်ဆုံး (VPS မလို)

Mac ပေါ်မှာ server run နေတဲ့အချိန်၊ terminal အသစ်တစ်ခုမှာ:

```bash
brew install cloudflared

# ခဏတာ URL တစ်ခု (စမ်းကြည့်ဖို့ — terminal ပိတ်ရင် ပျက်မယ်)
# သတိ: server က HTTPS (self-signed) ဖြစ်လို့ https:// + --no-tls-verify ဖြစ်ရမယ်
cloudflared tunnel --url https://127.0.0.1:8443 --no-tls-verify
# → https://random-words-1234.trycloudflare.com  လိုမျိုး URL ထွက်လာမယ်
```

အဲ့ URL ကို ဖုန်း (data/WiFi ဘာမဆို) မှာ ဖွင့် → login → CCTV ကြည့်။

**အမြဲတမ်း URL** (ကိုယ်ပိုင်ဒိုမိန်း ရှိရင်):

```bash
cloudflared tunnel login
cloudflared tunnel create mhtcam
cloudflared tunnel route dns mhtcam cam.example.com
cloudflared tunnel run --url https://127.0.0.1:8443 --no-tls-verify mhtcam
```

**Mac မှာ အမြဲ run (domain မပြောင်း၊ boot မှာ အလိုလိုစ) — အကြံပြုတဲ့ နည်း**

```bash
./deploy/setup-mac-tunnel.sh cam.example.com
```

`cloudflared login` → tunnel ဖန်တီး → DNS route → `config.yml` → launchd (server + tunnel + caffeinate)
အားလုံး အလိုလို လုပ်ပြီး URL + admin password ကို ပြတယ်။

```bash
# ဖုန်း/4G ကနေ ဝင်တဲ့အခါ email OTP ပါ ထပ်ခံချင်ရင် (Zero Trust Access)
CF_API_TOKEN=xxx ./deploy/setup-mac-tunnel.sh cam.example.com --access you@example.com

./deploy/setup-mac-tunnel.sh --status      # run နေသလား / log / HTTP စစ်
./deploy/setup-mac-tunnel.sh --uninstall   # launchd ၃ ခု ဖျက်
```

| လိုချင်တာ | ရ/မရ | ဘယ်လိုလုပ် |
| --- | --- | --- |
| Terminal ပိတ်လည်း run | ✅ | launchd `KeepAlive` (server + tunnel) |
| Mac reboot လည်း ပြန်စ | ✅ | `RunAtLoad` (login ဝင်ပြီးရင်) |
| Mac အိပ်မသွား | ✅ | `local.mhtcam.awake` → `caffeinate -i -m -s` (`--no-awake` နဲ့ ပိတ်နိုင်) |
| ဖုံး (lid) ပိတ်လည်း run | ❌ | ဖုံးပိတ်ရင် macOS က အိပ်တယ် — ဖုံးဖွင့်ထားပါ / power ချိတ်ထားပါ |
| Stream ပြတ်ရင် ပြန်ချိတ် | ✅ | viewer က `/live` ကို error/12s stall မှာ auto-reconnect (backoff 0.7→6s) |
| Proxy က stream ဖြတ်မချ | ✅ | server က ပုံအသစ်မရှိရင် ၅ စက္ကန့်တစ်ခါ နောက်ဆုံးပုံ ပြန်ပို့ (heartbeat) |

> **Zero Trust (email OTP)** — `--access` သုံးရင် API token တစ်ခု လိုတယ်:
> [dash.cloudflare.com/profile/api-tokens](https://dash.cloudflare.com/profile/api-tokens) → Create Token →
> permission **Access: Apps and Policies → Edit** (account scope)။ Token မရှိရင် script က
> dashboard မှာ ကိုယ်တိုင်ဖန်တီးရမယ့် အဆင့်တွေကို ပြပေးတယ်။
> ဒါဆိုရင် URL ဖွင့်တာနဲ့ Cloudflare login (email → PIN) ခံမယ်၊ ပြီးမှ admin password ခံမယ် — နှစ်ဆ။

quick tunnel (`./tunnel.sh`) ကတော့ စမ်းဖို့ပဲ — URL က run တိုင်း ပြောင်းတယ်၊ terminal ပိတ်ရင် ပျက်တယ်။

> ဒီနည်းမှာ Mac က အပြင်ကို port မဖွင့်ရဘူး (outbound ပဲ) — router setting မလိုဘူး။  
> ဒါကြောင့် အိမ် WiFi နောက်က ထွက်နေတဲ့ Mac အတွက် အကောင်းဆုံး။



---

## ၂။ VPS + reverse SSH + Caddy (ကိုယ်ပိုင် ဒိုမိန်း)

VPS တစ်ခု (DigitalOcean/Hetzner/Vultr — $4/လ လောက်) ရှိပြီးသားဆိုရင်:

**VPS ပေါ်မှာ (တစ်ခါပဲ):**

```bash
sudo apt install caddy -y
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile     # cam.example.com ကို ကိုယ့်ဒိုမိန်းနဲ့ ပြင်ပါ
sudo systemctl reload caddy
```

DNS မှာ `cam.example.com` → VPS IP (A record) ထားပါ။ Caddy က HTTPS certificate ကို  
အလိုလို ယူပေးမယ်။

**Mac ပေါ်မှာ — tunnel ဖွင့်ပါ:**

```bash
chmod +x deploy/tunnel-reverse-ssh.sh
./deploy/tunnel-reverse-ssh.sh user@VPS_IP
# (autossh မရှိရင် brew install autossh)
```

ဒါဆို `VPS:127.0.0.1:8443` → `Mac:127.0.0.1:8443` ရောက်မယ်။ boot မှာ အလိုလို စေချင်ရင်  
`deploy/local.mhtcam.tunnel.plist` ကို ကြည့်ပါ။

**Caddy မသုံးဘဲ nginx:** `deploy/nginx-owncam.conf` ကို သုံးပါ။

> အရေးကြီး — proxy က MJPEG stream ကို buffer မလုပ်ရပါ။ Caddy မှာ `flush_interval -1`၊  
> nginx မှာ `proxy_buffering off` (ဖိုင်တွေမှာ ထည့်ပေးထားပြီး)။ မဟုတ်ရင် ပုံ ၅–၁၀ စက္ကန့် နောက်ကျမယ်။



---

## ၃။ Tailscale — VPN (public URL မလို)

Mac နဲ့ ဖုန်း နှစ်ခုလုံးမှာ Tailscale ထည့်ပြီး တူညီတဲ့ account နဲ့ login လုပ်ရုံ:

```bash
brew install tailscale && sudo tailscaled install-system-daemon && tailscale up
tailscale ip -4        # ဥပမာ 100.101.102.103
```

ဖုန်းက `https://100.101.102.103:8443` (Mac ရဲ့ Tailscale IP) ကို ဖွင့်ရုံ။  
Internet ပေါ် လုံးဝ မပေါ်ဘူး — ကိုယ့် device တွေပဲ မြင်နိုင်တယ်။  
Tailscale က HTTPS cert လိုရင် `tailscale cert` သုံးနိုင်တယ် (self-signed warning မလိုအောင်)။

---

## လုံခြုံရေး (public ပေါ် တင်မယ်ဆိုရင် မဖြစ်မနေ)

1. **admin password ခိုင်မာတာထားပါ** — `--admin-pass 'ရှည်တဲ့စကားလုံး'` (မပေးရင် random ထုတ်ပြီး  
   `certs/admin.pass` မှာ သိမ်းတယ်)။ ပထမဆုံး ပြောင်းဖို့ မမေ့ပါနဲ့။
2. **Google 2FA ဖွင့်ထားပါ** — `firebase.json` ရှိရင် viewer က Google login (admins list) ကို  
   သုံးတယ်။ Firebase Console → Authentication → Sign-in method → Google ကို enable လုပ်ပါ။
3. **Cloudflare Access** (နည်းလမ်း ၁ အတွက်) — Zero Trust → Access → Application နဲ့  
   `cam.example.com` ကို email OTP နောက်မှာ ချထားလို့ရတယ်။ အဲ့ဆို login page မတိုင်ခင်  
   Cloudflare က အရင်စစ်တယ်။
4. **Router မှာ 8443 ကို port-forward မလုပ်ပါနဲ့** — tunnel/VPN နည်းလမ်းတွေက  
   အပြင်ကို port မဖွင့်ဘဲ အလုပ်လုပ်တယ်။ port-forward လုပ်ရင် ဖုန်း upload link အတွက်သာ  
   လိုတယ် (ဖုန်း camera မသုံးရင် မလိုဘူး)။
5. **`--token` ကို သတ်မှတ်ထားပါ** — ဖုန်း `/frame` upload လုပ်တဲ့ token က random ဖြစ်နေတယ်;  
   server restart တိုင်း ပြောင်းမယ်။ သတ်မှတ်ထားရင် link မပြောင်းဘူး။
6. **`cctv.json` မှာ camera password မရှိဘူး** — user ပဲ သိမ်းတယ်၊ URL ထဲက password ကို  
   `mask_url()` နဲ့ ဖုံးထားတယ်။ ဒါပေမယ့် `cctv.json` ကို git မတင်ပါနဲ့ (`.gitignore` မှာ ပါပြီး)။

---

## စမ်းနည်း (tunnel မဖွင့်ခင်)

```bash
# 1) local မှာ အရင်စမ်း
cd "mht-camera (2)"
python3 owncam_server.py --port 8443 --admin-pass 'strong-pass-here'
# → https://127.0.0.1:8443/viewer  (browser: Advanced → Proceed)

# 2) tunnel ဖွင့်ပြီး အပြင်က URL နဲ့ စမ်း
curl -I https://random-words.trycloudflare.com/login
# 200/302 ရရင် OK
```

ဖုန်း (4G) နဲ့ အဲ့ URL ဖွင့် → login → **WiFi CCTV → WiFi စကင်မယ်** → camera ချိတ် → **▦ Camera wall**။
