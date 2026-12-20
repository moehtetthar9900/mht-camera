# MHT Camera — WiFi CCTV viewer (v6) · ကိုယ်ပိုင် WiFi ပေါ်က CCTV / ဖုန်း camera ကို လှမ်းကြည့်တဲ့ Tool

> **ဒီ folder = `mht-camera (2)` — MacBook အတွက် ဆက်လုပ်တဲ့ မိတ္တူ။**
> အရင် လုပ်ခဲ့သမျှ (v1–v3, Firebase, PWA, VPS/Cloudflare setup) ကို `../mht-camera (1)/` မှာ
> ပြောင်းမထားဘဲ သိမ်းထားတယ်။ ဒီ folder က (1) ကို ပွားထားတာ ဖြစ်လို့ အားလုံး ပါပြီ။
>
> **အသစ်ထည့်ထားတာ (v6):** HD/SD (main/sub stream) ရွေး · ⟳ reconnect · အခန်းအလိုက် filter ·
> wall မှာ motion/fps/snapshot · `start.sh` · အောက်မှာ "v6" section ကြည့်ပါ

## 🎯 WiFi CCTV Tool — v6 (အခု site ရဲ့ အဓိက လုပ်ငန်းတာဝန်)

အခုကစပြီး ဒီ site က **WiFi တူတဲ့ CCTV (IP camera) တွေကို ကြည့်တဲ့ tool** ဖြစ်ပါတယ်။
ဖုန်း camera (OwnCam) လမ်းကြောင်းက ဆက်ရှိပေမယ့် ဇာတ်ကောင်က CCTV ပါ။

```
[ Mac (server) ]  ──(1) ping sweep + ARP + port scan──▶  WiFi ပေါ်က device စာရင်း
                  ──(2) RTSP/ONVIF probe──────────────▶  ဘယ်ဟာ camera လဲ
                  ──(3) ffmpeg -i rtsp://… ───────────▶  JPEG frames (RAM)  ──▶ viewer tiles
```

**အမြန် စတင်ရန် (Mac / Linux)**

```bash
cd "mht-camera (2)"
chmod +x start.sh && ./start.sh        # python3 + ffmpeg စစ်ပြီး server စ
# → https://127.0.0.1:8443/viewer  (browser: Advanced → Proceed → login)

# ဖုန်း/အိမ်အပြင်ကနေ (site ကနေ) စမ်းချင်ရင် — terminal အသစ်မှာ:
./tunnel.sh                            # → https://…trycloudflare.com URL ထွက်လာ
```

**အသုံးပြုနည်း (၃ ဆင့်)**

1. Mac မှာ `python3 owncam_server.py` (ffmpeg လိုတယ် — `brew install ffmpeg`)
2. Viewer ဖွင့် → **📷 WiFi CCTV** panel → **WiFi စကင်မယ်**
3. တွေ့လာတဲ့ camera row မှာ user/pass ထည့် → **ချိတ်မယ်** → tile ပေါ်လာ → နှိပ်ကြည့်

| လုပ်ဆောင်ချက် | ဘယ်လိုလုပ်သလဲ |
|---|---|
| **WiFi စကင်နာ** | `/cctv/scan` — background thread: ping sweep (254 host) → ARP/MAC → vendor → port scan (554/8554/8000/37777/34567/9100/62078 …) → RTSP `OPTIONS` + HTTP `<title>` + ONVIF WS-Discovery |
| **camera ခွဲခြားခြင်း** | `lan_scan.classify()` — IP camera / Router / Printer / iPhone / Computer … ; camera ကို `CAMERA` tag နဲ့ ပြ |
| **stream ဆွဲခြင်း** | `RtspCam` worker — `ffmpeg -rtsp_transport tcp -i rtsp://… -filter_complex split` → MJPEG (pipe:1) + 64×48 gray (pipe:n) |
| **motion detection** | gray pipe ရဲ့ mean-abs-frame-diff (0..1) — ဖုန်း page နဲ့ အတူတူ score; motion ဆို badge + sound + snapshot + auto record |
| **user/pass မသိရင်** | `rtsp_candidates()` က Hikvision `/Streaming/Channels/101`, Dahua `/cam/realmonitor?channel=1&subtype=0`, XMEye, `/live/ch0`, `/stream1` … ကို တစ်ခုချင်း စမ်းပေးတယ် (မအောင်ရင် နောက်ဟာ) |
| **ကိုယ်တိုင်ထည့်ခြင်း** | panel က RTSP URL အကွက်မှာ `rtsp://user:pass@192.168.1.64:554/…` ထည့် → ထည့်မယ် |
| **သိမ်းထားခြင်း** | ချိတ်ထားတဲ့ camera တွေ `cctv.json` (0600) မှာ သိမ်း → server restart ရင် အလိုအလျောက် ပြန်ချိတ် (`--no-cctv` နဲ့ ပိတ်နိုင်) |
| **ဖျက်ခြင်း** | row က **ဖျက်မယ်** → worker ရပ်၊ `cctv.json` ကနေ ဖျက် |
| **နာမည် / အခန်း ပြင်ခြင်း** | row က **✎** → နာမည် (ဥပမာ `Gate Cam`) + အခန်း/နေရာ (ဥပမာ `ရှေ့ခန်း`) → **သိမ်းမယ်**။ `cctv.json` မှာ သိမ်း၊ tile/wall/list အားလုံးမှာ ချက်ချင်း ပြောင်း |
| **▦ Camera wall** | ချိတ်ထားတဲ့ camera အားလုံးကို grid (၂/၃/၄ ကော်လံ) နဲ့ တစ်ချိန်တည်း ကြည့်။ tile နှိပ်ရင် အဲ့ camera ကို ရွေးပြီး stage ကို ပို့ |

**Endpoint အသစ်များ (အားလုံး login လိုတယ်)**

| Method | Path | လုပ်ဆောင်ချက် |
|---|---|---|
| GET | `/cctv/scan` | စကင်နေ အခြေအနေ (`running`, `stage`, `progress`, `found`) + ချိတ်ထားတဲ့ camera စာရင်း (`cams`) + `ffmpeg` ရှိမရှိ |
| POST | `/cctv/scan` | စကင်န စရန် (background) |
| POST | `/cctv/add?ip=&user=&pass=&vendor=&name=&url=&path=` | camera ထည့်/ချိတ် (url မပေးရင် candidate path တွေ အလိုအလျောက်စမ်း) |
| POST | `/cctv/rename?id=&name=&room=` | နာမည် / အခန်း ပြောင်း (`cctv.json` မှာ သိမ်း) |
| POST | `/cctv/remove?id=` | ဖျက် |
| POST | `/cctv/test?url=` | URL တစ်ခု အလုပ်လုပ်မလုပ် ffmpeg နဲ့ ၁ frame စမ်း |

**မှတ်ချက် —** CCTV device တွေက `DEVICES` ထဲမှာ `kind: "cctv"`, `net: "CCTV"` နဲ့ ဝင်လာလို့
`/status`, `/live`, `/snapshot`, `/record`, `/autorecord`, recordings list အားလုံး အတိုင်း အလုပ်လုပ်တယ်။
ဒါကြောင့် **Record / Auto on motion / Snapshot** တွေက CCTV အတွက်လည်း ရပါတယ်။

**ဘာမလုပ်နိုင်လဲ (သိထားရမယ်) —** ဖုန်း (Android/iPhone) ရဲ့ camera ကို app/page မရှိဘဲ
လှမ်းဖွင့်လို့ မရပါ။ စကင်နာက ဖုန်းကို device အဖြစ်ပဲ မြင်တယ်။ stream ပေးထားတဲ့
IP camera / CCTV / phone ပေါ်က IP Webcam app မျိုးကိုပဲ ချိတ်ကြည့်နိုင်တယ်။

ဒီ tool က **ကိုယ့်ဖုန်းတွေရဲ့ camera ကို ကိုယ့် PC ကနေ live ကြည့်ဖို့** အတွက် ဖြစ်ပါတယ်။
ဖုန်းမှာ app သွင်းစရာ မလိုဘဲ **ဖုန်း browser ကနေတင်** camera ဖွင့်ပြီး ကိုယ့် PC ဆီ ပို့ပါတယ်။
Phone owner (သင်ကိုယ်တိုင်) က "▶ စတင်ပါ" နှိပ်ပြီး browser permission ခွင့်ပြုမှသာ camera ပွင့်တာမို့
သူများရဲ့ device ကို ခွင့်မပြုဘဲ ဝင်ကြည့်တာ လုံးဝ မဖြစ်နိုင်ပါဘူး။

```
[ ဖုန်း browser ]  --HTTPS (JPEG frames, token)-->  [ owncam_server.py (PC) ]  <-- viewer (127.0.0.1 only)
  phone.html                                          RAM only, disk မသိမ်း          viewer.html
```

### v5 — နာမည်/အခန်း + Camera wall + Remote

**၁။ နာမည် / အခန်း (room)**

- Viewer → ချိတ်ထားတဲ့ camera row က **✎** → `နာမည်` + `အခန်း/နေရာ` → **သိမ်းမယ်**
- Server: `POST /cctv/rename?id=cctv-192-168-1-64&name=Gate+Cam&room=ရှေ့ခန်း`
- `cctv.json` မှာ `name` + `room` သိမ်း → restart ရင်လည်း ကျန်တယ်
- `/status` ရဲ့ device record မှာ `name` + `room` ပါလာ → rail card, stage title, wall label အားလုံး ပြောင်း
- အခန်း tag က list row မှာ chip အနေနဲ့ ပေါ် (ဥပမာ `ရှေ့ခန်း`)

**၂။ ▦ Camera wall (multi-camera grid)**

- **WiFi CCTV** panel က **▦ Camera wall** ခလုတ် → ချိတ်ထားတဲ့ camera အားလုံး တစ်ချိန်တည်း
- ကော်လံ ၂ / ၃ / ၄ ရွေး (`localStorage` မှတ်) · mobile မှာ ၂ ကော်လံ
- tile တစ်ခုချင်း `/live?id=…` MJPEG — camera ရဲ့ stream ကို နောက်တစ်ခေါက် မဖွင့်ဘဲ ရှိပြီးသား
  frame ကို ပဲ ဖတ်တယ် (worker က RAM ထဲ ထားပြီးသား)
- offline camera ကို မှောင်ပြီး `stream မလာသေးပါ` ပြ · tile နှိပ်ရင် အဲ့ camera ကို ရွေး → wall ပိတ် → stage
- wall ဖွင့်ထားတာ မှတ်ထား (`mhtcam.wall`) → reload ရင် ပြန်ပွင့်နေ

**၃။ Remote access (အိမ်အပြင်က ကြည့်ချင်ရင်)**

`deploy/README-remote.md` မှာ နည်းလမ်း ၃ ခု အဆင့်လိုက် —

| နည်းလမ်း | လိုတာ | အတိုချုပ် |
|---|---|---|
| Cloudflare Tunnel | မလို (အခမဲ့) | `cloudflared tunnel --url http://127.0.0.1:8443` → HTTPS URL |
| VPS + reverse SSH + Caddy | VPS + ဒိုမိန်း | `tunnel-reverse-ssh.sh` + `deploy/Caddyfile` |
| Tailscale | app တစ်ခု | `https://100.x.x.x:8443` (internet ပေါ် မပေါ်) |

Server ဘက်က ပြင်ထားတာ: `/live` မှာ `X-Accel-Buffering: no` header ထည့် (nginx buffer မလုပ်အောင်)၊
Cloudflare header (`CF-Connecting-IP`) ကို `_client_ip()` က ဖတ်ပြီးသား၊ `--public-ip` / `--public-port` ကလည်း ရှိပြီးသား။

### v6 — HD/SD · reconnect · room filter · wall live info

| အသစ် | အသေးစိတ် |
|---|---|
| **HD / SD (main / sub stream)** | camera row က `HD` ခလုတ် → `SD` ကို နှိပ်ရင် sub stream (`/Streaming/Channels/102`, `subtype=1`, XMEye `stream=1` …) ကို ပြောင်းပြီး ပြန်ချိတ်။ ဖုန်း/လက်ပ်တော့ပ်မှာ camera ၄–၆ လုံး wall ကြည့်ရင် SD က CPU/bandwidth ကို သိသိသာသာ သက်သာစေတယ်။ `cctv.json` မှာ `quality` သိမ်း |
| **⟳ reconnect** | camera reboot/wifi ပြတ်ပြီးနောက် ပြန်မလာရင် row က ⟳ → worker အသစ်ချက်ချင်း ပြန်စ (`POST /cctv/restart`) |
| **အခန်းအလိုက် filter** | camera ၂ ခုအထက် အခန်းခွဲထားရင် `#roomChips` chips ပေါ်လာ (အားလုံး / ရှေ့ခန်း / Back …) — list နဲ့ wall နှစ်ခုလုံး စစ်ထုတ် |
| **wall live info** | tile တစ်ခုချင်း fps (သို့) `offline`, motion ဆိုရင် လိမ္မော်ရောင် ဘောင် + `● MOTION`, hover ရင် 📷 snapshot |
| **room အလိုက် အစီအစဉ်** | list နဲ့ wall ကို room → name အလိုက် sort (အခန်းမရှိတာ နောက်ဆုံး) |
| **endpoint အသစ်** | `POST /cctv/quality?id=&q=main|sub`, `POST /cctv/restart?id=` (login လို) |
| **`start.sh`** | python3/ffmpeg ရှိမရှိစစ်ပြီး run — `./start.sh --port 9443` စသဖြင့် option ပေးလို့ရ |

### v7 — login guard (401 / 403) · PW (password ပြန်ထည့်)

| အသစ် | အသေးစိတ် |
|---|---|
| **401 / 403 ခွဲပြီး ရပ်** | ffmpeg ရဲ့ error ကို `401` (password မှား) / `403` (account lock) / `404` (path မှား) / `net` (မချိတ်ရ) ဆိုပြီး ခွဲပြီး row မှာ မြန်မာလို ပြ။ **401/403 ဆိုရင် နောက်ထပ် URL တွေကို မစမ်းတော့ဘဲ worker ရပ်တယ်** — အရင် version က candidate URL ၁၀ ခုကို စက္ကန့်ပိုင်းအတွင်း အလှည့်ကျ စမ်းလို့ Dahua က "5 failed login → account lock / IP blacklist" ဖြစ်သွားတယ် (အဲ့ဒါက 403) |
| **cool-down** | 401 တစ်ခါဆို ၆၀ စက္ကန့်၊ 403 ဆို ၅ မိနစ်၊ ၁၀ မိနစ်အတွင်း ၃ ကြိမ်မှားရင် ၅ မိနစ် အတင်းစောင့်ခိုင်းတယ်။ စောင့်နေစဉ် ⟳ / PW နှိပ်ရင် "စောင့်နေဆဲ — N စက္ကန့်" ဆိုပြီး ငြင်းတယ် → camera ကို ထပ်မနှောက်ဘူး |
| **PW — user/pass ပြန်ထည့်** | ချိတ်ပြီးသား camera row မှာ **PW** ခလုတ် → user/pass အသစ်ထည့် → `POST /cctv/creds?id=&user=&pass=` → URL တွေ အသစ်ပြန်ဆောက်ပြီး ချိတ် (အရင် ✕ ဖျက်ပြီး ပြန်ထည့်ရတာမလိုတော့) |
| **wall tile မှာ အကြောင်းပြချက်** | offline tile က `stream မလာသေးပါ` အစား `password မှားနေတယ်` / `camera က account lock လုပ်ထားတယ်` ဆိုပြီး တိုက်ရိုက်ပြ |

### MacBook မှာ အမြဲ run + ကိုယ်ပိုင် domain (auto start)

`./tunnel.sh` က **စမ်းဖို့** ပဲ — URL က run တိုင်း ပြောင်း၊ terminal ပိတ်ရင် ပျက်တယ်။
**အမြဲ အလုပ်လုပ်နေစေချင်** (domain မပြောင်း၊ Mac ပိတ်ဖွင့်လည်း အလိုလိုပြန်) ဆိုရင် ဒါကို တစ်ခါပဲ run ပါ:

```bash
cd "mht-camera (2)"
./deploy/setup-mac-tunnel.sh          # default domain: mhtcamera.callmekoko.cv
```

လုပ်ပေးတာ —

| အဆင့် | ဘာလုပ်လဲ |
|---|---|
| 1 | `cloudflared` ရှိမရှိ စစ် (မရှိရင် `brew install`) |
| 2 | `cloudflared tunnel login` — browser ပွင့်လာ → domain authorize |
| 3 | tunnel `mhtcam` ဖန်တီး (ရှိပြီးသားဆို ပြန်သုံး) |
| 4 | `mhtcamera.callmekoko.cv` → tunnel DNS route (`--overwrite-dns` — VPS tunnel ကို ညွှန်နေရင် ဒီ Mac ကို ရွှေ့ပေးတယ်) |
| 5 | `~/.cloudflared/config.yml` — ingress `https://127.0.0.1:8443` + `noTLSVerify` |
| 6 | launchd `local.mhtcam.server` (Terminal window ထဲမှာ server စ — Local Network permission အတွက်) + `local.mhtcam.tunnel` (cloudflared) + `local.mhtcam.awake` (caffeinate) — `RunAtLoad` → boot မှာ စ |
| 7 | URL + admin password ကို ပြ |

ရွေးချယ်စရာ flag —

```bash
./deploy/setup-mac-tunnel.sh --no-awake   # caffeinate မထည့်
./deploy/setup-mac-tunnel.sh --status                     # run နေသလား + log + HTTP စစ်
./deploy/setup-mac-tunnel.sh --uninstall                  # launchd ၃ ခု ဖျက်
```

**လိုအပ်ချက် ၄ ခု**

1. **domain က Cloudflare ပေါ်မှာ ရှိရမယ်** (nameserver ကို Cloudflare ကို ညွှန်ထား) — `mhtcamera.callmekoko.cv` ရဲ့ CNAME ကို script က ဒီ Mac ရဲ့ tunnel ဆီ ရွှေ့ပေးမယ်။ တခြား domain သုံးချင်ရင် arg နဲ့ ပေးပါ။
2. **MacBook က အိမ် WiFi (camera တွေရှိတဲ့ WiFi) ပေါ် ချိတ်ထားရမယ်** — server က အဲ့ WiFi ပေါ်က camera တွေကို ဖတ်တာမို့။
   **server က "MHT Camera server" Terminal window ထဲမှာ run တယ်** — macOS 15+ က launchd agent ကို
   Local Network permission မပေးလို့ (WiFi scan က device 0 ခု ဖြစ်တယ်)။ အဲ့ window ကို **မပိတ်ပါနဲ့** —
   `Cmd+M` နဲ့ minimize ထားလို့ရ။ ပိတ်မိရင် `deploy/run-server.command` ကို double-click (သို့) setup script ပြန် run။
3. **Mac အိပ်မသွားရ** — script က `caffeinate -i -m -s` ကို launchd agent (`local.mhtcam.awake`)
   နဲ့ တင်ပေးထားတယ် (power ချိတ်ထားရင် အလုပ်လုပ်တယ်)။ ဖုံး (lid) ပိတ်ထားရင်တော့ macOS က
   အိပ်တယ် — ဖုံးဖွင့်ထားပါ (သို့) `sudo pmset -c sleep 0` နဲ့ ချိန်ညှိပါ။
4. **တံခါးခံတာ = Firebase admin Gmail** — URL က public ဖြစ်လို့ login page ကပဲ ခံတယ်။
   `firebase.json` ထဲက `admins` list (ဥပမာ `moehtetthar30@gmail.com`) နဲ့ပဲ Google sign-in ဝင်လို့ရမယ်၊
   တခြား Gmail ဆိုရင် "ခွင့်မပြုထားပါ" နဲ့ ငြင်းမယ်။ Cloudflare Access/OTP မလိုပါ။
   **လိုတာ ၁ ခု** — Firebase Console → Authentication → Settings → **Authorized domains** မှာ
   `mhtcamera.callmekoko.cv` ထည့်ထားပါ — ဒီ domain က အရင်ကတည်းက ထည့်ထားပြီးသား ဖြစ်နိုင်တယ် (မထည့်ရင် `auth/unauthorized-domain`)။
   Password login က fallback အနေနဲ့ ကျန်နေတယ် (`certs/admin.pass`) — လုံးဝပိတ်ချင်ရင် `--admin-pass`
   ကို ရှည်ခိုင်မာတာထားပါ။

**Stream မပြတ်အောင်** — Cloudflare/မိုဘိုင်း network က long-lived MJPEG ကို ဖြတ်တတ်လို့
- server က ပုံအသစ်မရှိရင် ၅ စက္ကန့်တစ်ခါ နောက်ဆုံးပုံကို ပြန်ပို့ (heartbeat — proxy idle timeout မဖြစ်)
- viewer က `/live` ပြတ်ရင် (error / ၁၂ စက္ကန့် frame မလာ) အလိုလို ပြန် connect (0.7→6s backoff)၊
  screen ပြန်ပေါ်ချိန်/online ပြန်ဖြစ်ချိန်လည်း ပြန်ချိတ်

**စစ်ဆေးရန်**

```bash
launchctl list | grep mhtcam            # သုံးခု ပေါ်နေရမယ် (server / tunnel / awake)
./deploy/setup-mac-tunnel.sh --status   # တစ်ချက်တည်း စစ်
curl -sk https://127.0.0.1:8443/auth/config   # "enabled": true ဖြစ်ရမယ် (Google login ON)
tail -f /tmp/mhtcam-server.log          # server log
tail -f /tmp/mhtcam-tunnel.log          # tunnel log
curl -I https://mhtcamera.callmekoko.cv/login   # အပြင်ကနေ 200/302 ရရမယ်
```

**ရပ်ရန် / ဖျက်ရန်**

```bash
launchctl unload ~/Library/LaunchAgents/local.mhtcam.server.plist
launchctl unload ~/Library/LaunchAgents/local.mhtcam.tunnel.plist
```

### Google Sign-In (Firebase) — admin allowlist

`firebase.json` (repo root) မှာ Web SDK config နဲ့ ခွင့်ပြုထားတဲ့ admin email စာရင်း ရှိတယ်:

```json
{
  "apiKey": "…", "authDomain": "mht-camera.firebaseapp.com", "projectId": "mht-camera",
  "appId": "…",
  "admins": ["moehtetthar30@gmail.com", "moehtetthar.tky@gmail.com", "moehtetshineoo179@gmail.com"]
}
```

**Flow:** login page → `firebase.auth().signInWithPopup/Redirect(GoogleAuthProvider)` → ID token → `POST /auth/firebase` → server က
`identitytoolkit.googleapis.com/v1/accounts:lookup` နဲ့ token စစ် → email က `admins` ထဲ ပါမပါ စစ် → ပါမှ session cookie ပေး။
(email မပါရင် `403 not_allowed`, token မမှန်ရင် `401`)

**Firebase Console မှာ လုပ်ထားရမယ့်အရာ ၂ ခု**
1. Authentication → Sign-in method → **Google → Enable**
2. Authentication → Settings → **Authorized domains → Add domain** → `mhtcamera.callmekoko.cv`

**Endpoints**

| Method | Path | လုပ်ဆောင်ချက် |
|---|---|---|
| GET | `/auth/config` | Public — login page အတွက် Firebase config (enabled/apiKey/authDomain/projectId/appId) |
| POST | `/auth/firebase` | `{"idToken": "…"}` → admin ဆိုရင် cookie ပေး + `{"ok":true,"email":…}` |

Password login (`/login` form) က fallback အနေနဲ့ ဆက်ရှိတယ် (details ထဲ ဖုံးထား)။

## 🔐 Login / Remote access

အရင် version တွေမှာ viewer ကို `127.0.0.1` ကနေပဲ ဖွင့်လို့ရတယ်။ အခု **session login** ပါလာလို့ ဖုန်း/တခြား device ကနေလည်း ဝင်ကြည့်လို့ရပြီ —

| Endpoint | လုပ်ဆောင်ချက် |
|---|---|
| `GET /login` | Login page (public) |
| `POST /login` (`password=…`) | မှန်ရင် `owncam_session` cookie (HttpOnly · Secure · SameSite=Lax · 7 ရက်) ပေးပြီး `/viewer` ကို ပို့ |
| `GET /logout` | Cookie ဖျက်ပြီး `/login` ကို ပြန် |

**ဘယ်သူ ဝင်လို့ရလဲ:**
1. **Localhost** (SSH tunnel ဒါမှမဟုတ် PC ပေါ်က တိုက်ရိုက်) — login မလို (CF header မပါရင် local)
2. **Cookie ရှိသူ** — `/login` မှာ admin password ထည့်ထားသူ

**Password က ဘယ်ကလာ:** `--admin-pass` နဲ့ ကိုယ်တိုင်ပေးနိုင်၊ မပေးရင် run တိုင်း အလိုအလျောက်ထုတ်ပြီး `certs/admin.pass` မှာ သိမ်း (restart လည်း မပြောင်း) — terminal/journal မှာ ပြထားတယ်။

**ကာကွယ်ချက်များ**
- Cookie ကို HMAC-SHA256 နဲ့ sign (`certs/session.key`, 0600) — အတုလုပ်လို့မရ
- မှားတဲ့ password ၈ ကြိမ်ဆက်တိုက် → IP ကို ၆၀ စက္ကန့် lock
- Login page က `noindex`
- Viewer/status/live/record/config/recordings/snapshots — အားလုံး auth မရှိရင် 403 (viewer က `/login` ကို redirect)

**ဖုန်းကနေ သုံးနည်း**
1. `https://mhtcamera.callmekoko.cv/login` → password ထည့်
2. Live tiles, Record, Snapshot, sensitivity slider အားလုံး ဖုန်း screen မှာ အဆင်ပြေအောင် responsive လုပ်ထားတယ်

## 🪟 Viewer UI (glassmorphism) — WiFi → device → live

Viewer ကို ဖွင့်လိုက်ရင် အပေါ်မှာ **လက်ရှိ network နာမည်**၊ အောက်မှာ အဲ့ network ထဲက **device ကတ်များ**၊ ကတ်တစ်ခုကို နှိပ်ရင် **အောက်မှာ camera stream** ပေါ်တယ်။

- **Network နာမည် ဘယ်ကလာ:** phone page မှာ ရိုက်ထည့်တဲ့ *WiFi / အုပ်စု အမည်* (`&net=Home WiFi`) — မထည့်ရင် server က ဖုန်းရဲ့ public IP နဲ့ အုပ်စုခွဲတယ်
- Network တစ်ခုထက်ပိုရင် hero အောက်မှာ chip နဲ့ ရွေးလို့ရ
- Device ကတ်: avatar (အမည်ရဲ့ ပထမစာလုံး ၂ ခု) · status dot (စိမ်း=online) · fps · resolution · MOTION / REC badge
- Stage: live MJPEG · motion meter · Record / Snapshot / Auto · Full · sensitivity slider · snapshot toggle
- ရွေးထားတဲ့ device ကို browser မှာ မှတ်ထား (`localStorage`), device မရှိရင် ပထမ online device ကို အလိုအလျောက်ရွေး

`/status` က `networks` array ပါ ပြန်တယ် — `[{key, name, devices, online}]`။

## 📲 ဖုန်းထဲ Install (PWA)

Site ကို app တစ်ခုလို home screen ပေါ် install လုပ်လို့ရတယ် — manifest + service worker + icons အားလုံး ပါပြီ။

| Platform | လုပ်နည်း |
|---|---|
| **Android (Chrome)** | `https://mhtcamera.callmekoko.cv/login` ဖွင့် → ညာဘက် ⋮ menu → **Add to Home screen / Install app** (သို့) viewer toolbar က **📲 Install** ခလုတ် |
| **iPhone (Safari)** | Share (⬆) → **Add to Home Screen** → Add (Safari မှာ install prompt မရှိလို့ ကိုယ်တိုင်လုပ်ရ) |
| **Desktop (Chrome/Edge)** | address bar ညာဘက်က install icon |

Install လုပ်ပြီးရင် —
- standalone window (browser bar မပါ) နဲ့ ပြင်တယ်, `start_url` က `/viewer` (login cookie ရှိရင် တိုက်ရိုက်ဝင်)
- `theme-color` #080b14, icon က camera mark, app name **MHT Camera**
- service worker က shell (`/login`, `/viewer`, icons) ကို cache လုပ်ထားလို့ connection အားနည်းချိန် reload လည်း စာမျက်နှာ ပေါ်တယ် — ဒါပေမယ့် `/status` `/live` `/frame` `/snapshots` `/recordings` တွေကို **လုံးဝ မသိမ်း** (stream က တိုက်ရိုက်ဖြစ်ရမယ်)
- iOS မှာ icon/apple-touch-icon ကို `apple-touch-icon.png` ကနေယူ

**စမ်းပြီးရလဒ်:** `navigator.serviceWorker` registered ✅ · manifest `start_url=/viewer`, `display=standalone` ✅ · Chrome `Page.getInstallabilityErrors` → error မရှိ ✅

## အသစ်ထည့်ထားတဲ့ Feature များ (v3)

| Feature | အလုပ်လုပ်ပုံ |
|---|---|
| **📸 Motion snapshot** | Motion စဖြစ်တာနဲ့ အဲ့ frame ကို `snapshots/` ထဲ JPEG အနေနဲ့ အလိုအလျောက် သိမ်းတယ် (device တစ်ခုကို ၅ စက္ကန့်ခြား၊ နောက်ဆုံး ၁၂၀ ပုံပဲ ထား)။ Viewer ရဲ့ Snapshot grid မှာ မြင်ရတယ် |
| **🎚 Sensitivity slider** | Viewer ထဲက slider နဲ့ motion threshold ကို run နေတုန်း ချိန်ညှိလို့ရတယ် (restart မလို)။ "Save snapshot on motion" ကိုလည်း on/off လုပ်လို့ရ |
| **📜 Event log** | motion / snapshot / record / auto-record ဖြစ်ရပ်တွေကို အချိန်နဲ့တကွ မှတ်တမ်းတင်တယ် (နောက်ဆုံး ၂၀၀) |
| **🛠 Bug fixes** | Recording စတဲ့အချိန် fps/w/h မသေချာရင် 5 fps / 640×480 ကို fallback သုံး၊ dimension ကို even ဖြစ်အောင် ညှိ (MJPG decoder အတွက်) |

### v3 endpoint များ (localhost only)
| Method | Path | အလုပ်လုပ်ပုံ |
|---|---|---|
| POST | `/config?motion=0.02&snap=1\|0` | Motion threshold / snapshot toggle ကို runtime မှာ ပြောင်း |
| GET | `/snapshots/<name>.jpg` | Motion snapshot download |

## အသစ်ထည့်ထားတဲ့ Feature များ (v2)

| Feature | အလုပ်လုပ်ပုံ |
|---|---|
| **🎯 Motion detection** | ဖုန်း browser ပေါ်မှာတင် (64×48 grayscale frame-diff) တွက်ပြီး ရလဒ် `motion` score (0..1) ကို frame နဲ့အတူ ပို့တယ်။ ဖုန်း UI မှာ Motion bar မြင်ရတယ် |
| **⚠️ Motion alert (viewer)** | Motion ဖြစ်ရင် tile က လိမ္မော်ရောင်ဘောင်တက်ပြီး `● MOTION` badge လင်းတယ်။ Header က **🔔 Sound** ဖွင့်ထားရင် beep မြည်တယ်။ Motion အကြိမ်ရေကိုလည်း ရေတွက်တယ် |
| **⏺ Recording (manual)** | Tile ပေါ်က **● Record** နှိပ်ရင် ဖုန်းရဲ့ frames တွေကို PC ရဲ့ `recordings/` folder ထဲမှာ **Motion-JPEG `.avi`** ဖိုင်အဖြစ် သိမ်းတယ်။ **■ Stop recording** နှိပ်ရင် ရပ်တယ် |
| **🤖 Auto record on motion** | Tile ပေါ်က **auto on motion** ကို အမှန်ခြစ်ထားရင် motion စဖြစ်တာနဲ့ အလိုအလျောက် recording စပြီး၊ ၆ စက္ကန့်လောက် တိတ်ဆိတ်သွားရင် အလိုအလျောက် ရပ်တယ် |
| **🎞 Recordings list** | Viewer အောက်ပိုင်းမှာ recording ဖိုင်တွေ (name, size, time) စာရင်းနဲ့ **⬇ Download** link ပြတယ် |
| **🔆 Torch / 🔍 Zoom** | ဖုန်း browser/camera က ထောက်ပံ့ရင် ဖုန်း page မှာ Torch toggle နဲ့ Zoom slider ပေါ်လာတယ် (Android Chrome မှာ အလုပ်လုပ်တယ်၊ iPhone မှာ မရနိုင်တတ်ပါ) |

> Recording ဖိုင်တွေက **သင် ● Record နှိပ်ထားချိန် (သို့) auto-record ဖွင့်ထားချိန်မှာပဲ** `recordings/` ထဲ ရေးပါတယ်။
> Live frames တွေက ပြီးခါနည်းနည်း RAM ထဲပဲ ရှိပြီး server ရပ်ရင် ပျောက်တယ်။
> `.avi` ဖိုင်တွေကို **VLC** နဲ့ ဖွင့်ကြည့်လို့ရတယ် (browser ထဲမှာ တိုက်ရိုက်မဟုတ်ဘဲ download ဆွဲပြီးမှ ဖွင့်ပါ)။

### v2 endpoint များ (အားလုံး localhost only)
| Method | Path | အလုပ်လုပ်ပုံ |
|---|---|---|
| POST | `/record?id=Phone-1&action=start\|stop` | Manual recording စ/ရပ် |
| POST | `/autorecord?id=Phone-1&enabled=1\|0` | Motion-triggered auto-record ဖွင့်/ပိတ် |
| GET | `/recordings/<name>.avi` | Recording ဖိုင် download |
| GET | `/status` | Devices + motion + recording state + recordings list |

## MacBook — LAN scan (`lan_scan.py`)

WiFi ပေါ်မှာ ဘယ်က device တွေ ရှိလဲ၊ ဘယ်ဟာ IP camera လဲ ကို MacBook ကနေ စစ်ပေးတဲ့ script။
Python 3 standard library ပဲ လိုတယ် — `pip install` မလို၊ `sudo` မလို။

```bash
cd "mht-camera (2)"
python3 lan_scan.py                      # WiFi subnet တစ်ခုလုံး (default en0)
python3 lan_scan.py --cidr 192.168.1.0/24
python3 lan_scan.py --json devices.json  # viewer/server အတွက် JSON သိမ်း
python3 lan_scan.py --arp-only           # ping မလုပ်ဘဲ ARP cache ပဲ ဖတ် (အမြန်)
python3 lan_scan.py --ports 80,554,8000  # port စာရင်း ကိုယ်တိုင်သတ်မှတ်
```

လုပ်ဆောင်ချက် ၅ ဆင့် —

| ဆင့် | လုပ်တာ |
|---|---|
| 1 | default route interface (en0) ရဲ့ IP/netmask → subnet (သင့်အိမ် WiFi ဆို /24) |
| 2 | 254 host ကို ping sweep (thread 64) → ရှင်နေတဲ့ IP စာရင်း |
| 3 | `arp -an` → IP ↔ MAC; MAC prefix ကနေ vendor (Apple, Xiaomi, Hikvision, Dahua …) |
| 4 | port scan: 80/443/554/8554/8000/8080/37777/34567/9100/62078 … (~30 port) |
| 5 | အတည်ပြုချက် — RTSP `OPTIONS` (camera အမှန် ဟုတ်မဟုတ်), HTTP `Server`/`<title>`, ONVIF WS-Discovery (multicast 239.255.255.250:3702) |

ရလဒ် —

```
IP              MAC               VENDOR           KIND          DETAIL
192.168.1.1     a4:2b:b0:11:22:33 TP-Link          Router        ports 80,443 | TP-LINK Wireless Router
192.168.1.23    44:19:b6:aa:bb:cc Hikvision        IP camera     ports 80,554,8000 | RTSP stream | Hikvision-style
192.168.1.31    3c:ef:8c:00:11:22 Dahua            IP camera     ports 80,554,37777 | RTSP stream | Dahua
192.168.1.44    8c:77:12:aa:bb:cc Samsung          iPhone / iPad ports 62078 | iPhone of Verse
```

- **IP camera** တွေအတွက် `rtsp://<ip>:554/` URL ကို အဆုံးမှာ ပေးတယ် → VLC ထဲထည့်ပြီး ကြည့်လို့ရ (username/password လိုတတ်တယ်)
- **ဖုန်း (Android/iPhone)** က ဒီ scan မှာ device အဖြစ် ပေါ်လာမယ်၊ ဒါပေမယ့် **camera မပေါ်ဘူး** — ဖုန်းက camera ပို့နေမှ (OwnCam page/app run နေမှ) သာ တွေ့နိုင်တယ်။
- `--json` ဖိုင်ကို server ရဲ့ `/lan/scan` endpoint နဲ့ viewer panel မှာ ဆက်ပြဖို့ သုံးလို့ရမယ် (နောက်ဆင့်)

## Files

| File | အလုပ်လုပ်ပုံ |
|---|---|
| `start.sh` | တစ်ခလုတ် စတင်ရန် — python3/ffmpeg စစ်ပြီး server run |
| `tunnel.sh` | server ကို internet ပေါ် ခဏတင်ဖွင့် (cloudflared quick tunnel) → ဖုန်းကနေ စမ်းရန် |
| `deploy/setup-mac-tunnel.sh` | Mac မှာ **အမြဲ run** — ကိုယ်ပိုင် domain + launchd (boot မှာ အလိုလိုစ၊ ပြတ်ရင် ပြန်) |
| `lan_scan.py` | MacBook/Linux ကနေ WiFi ပေါ်က device + IP camera ရှာတဲ့ script (stdlib only) |
| `cctv.json` | ချိတ်ထားတဲ့ RTSP camera စာရင်း — name / room / url (runtime — git မတင်၊ 0600) |
| `deploy/README-remote.md` | အိမ်အပြင်က ကြည့်ရန် လမ်းညွှန် — Cloudflare Tunnel / VPS+SSH+Caddy / Tailscale + လုံခြုံရေး checklist |
| `deploy/Caddyfile` · `deploy/nginx-owncam.conf` | VPS reverse proxy (MJPEG buffer ပိတ်၊ HTTPS) |
| `deploy/tunnel-reverse-ssh.sh` · `deploy/local.mhtcam.tunnel.plist` | Mac → VPS reverse SSH tunnel (autossh / launchd) |
| `owncam_server.py` | PC ပေါ်မှာ run တဲ့ HTTPS server — ဖုန်း page နဲ့ viewer page ကို serve၊ frame တွေလက်ခံပြီး MJPEG stream ပြန်ပို့ |
| `static/phone.html` | ဖုန်း browser မှာဖွင့်တဲ့ page — camera ဖွင့်/ရပ်၊ ရှေ့/နောက်ကင်မရာ၊ အရည်အသွေး၊ fps ရွေးလို့ရ |
| `static/viewer.html` | PC မှာဖွင့်တဲ့ viewer — live tile, motion alert/sound, ● Record, auto on motion, snapshot, fullscreen, recordings list |
| `recordings/` | Record လုပ်ထားတဲ့ Motion-JPEG `.avi` ဖိုင်တွေ (server run တဲ့အခါ အလိုအလျောက် ဖန်တီး) |
| `certs/` | အလိုအလျောက် ထုတ်ပေးတဲ့ self-signed HTTPS certificate (IP ပြောင်းရင် အလိုအလျောက် အသစ်ထုတ်) |

Python 3 standard library + `openssl` (macOS/Linux မှာ ပါပြီးသား) ပဲ လိုပါတယ်။

---

## အသုံးပြုနည်း (ကိုယ်ပိုင် WiFi)

**1) PC မှာ server ဖွင့်ပါ**
```bash
cd mht-camera
python3 owncam_server.py
```
Terminal မှာ ဒီလို ပြပါမယ်:
```
  PC IP        : 192.168.2.66
  Phone URL    : https://192.168.2.66:8443/?t=AbC12
  Viewer (PC)  : https://127.0.0.1:8443/viewer
  Token        : AbC12
```
(ပထမဆုံးအကြိမ် macOS firewall က "incoming connections" ခွင့်ပြုမလားမေးရင် **Allow** ပေးပါ)

**2) PC မှာ viewer ဖွင့်ပါ**
Browser မှာ `https://127.0.0.1:8443/viewer` ဖွင့်ပါ → certificate warning ဆိုရင် **Advanced → Proceed** နှိပ်ပါ။

**3) ဖုန်းမှာ ဖွင့်ပါ**
- ဖုန်းကို **အဲ့ဒီ WiFi နဲ့ပဲ** ချိတ်ထားပါ (PC နဲ့ same network)
- ဖုန်း browser (Chrome / Safari) မှာ **Phone URL** ကို ရိုက်ထည့်ပါ
- Certificate warning ဆိုရင် **Advanced → Proceed / Visit this website** နှိပ်ပါ (ကိုယ့် PC ကိုယ်တိုင် ထုတ်ထားတဲ့ cert မို့ စိတ်ချပါ)
- **▶ စတင်ပါ** နှိပ်ပါ → browser က camera permission တောင်းပါမယ် → **Allow**
- အခုတော့ PC viewer မှာ live tile ပေါ်လာပါပြီ

**ရပ်ရန်:** ဖုန်းပေါ်က **■ ရပ်ပါ** (သို့) page ပိတ်လိုက်ပါ → ချက်ချင်း ရပ်သွားပါတယ်။ Server ရပ်ရန် PC terminal မှာ `Ctrl+C`။

---

## ကျောင်း project အတွက် — ဖုန်း hotspot နဲ့ စမ်းနည်း

1. ဖုန်း (A) မှာ **Personal Hotspot** ဖွင့်ပါ (password ထည့်ပါ)
2. PC ကို ဖုန်း (A) ရဲ့ hotspot နဲ့ ချိတ်ပါ
3. PC မှာ `python3 owncam_server.py` ကို **ပြန် run** ပါ (IP အသစ်၊ cert အသစ်၊ URL အသစ် ထုတ်ပေးပါမယ်)
4. ဖုန်း (A) ရဲ့ browser မှာ ပြထားတဲ့ Phone URL ကို ဖွင့်ပါ → ▶ စတင်ပါ
5. PC viewer မှာ ဖုန်း (A) ရဲ့ camera ကို live တွေ့ရပါမယ်
6. ဖုန်း (B) ရှိရင် — ဖုန်း (B) ကိုလည်း hotspot ချိတ်ပြီး URL ကို ဖွင့်၊ နာမည် `Phone-2` ပေးလိုက်ရင် tile နှစ်ခု တစ်ပြိုင်နက် မြင်ရပါမယ်

> hotspot မှာ phone → PC ချိတ်ဆက်မှု အဆင်မပြေရင် (carrier တချို့က client-to-client ပိတ်ထားတတ်တယ်) — ကိုယ့်အိမ် WiFi router နဲ့ပဲ စမ်းပါ။

---

## ဘယ်လိုအချက်တွေကြောင့် ဒါက "တရားဝင် / လုံခြုံ" ဖြစ်သလဲ (presentation မှာပြောဖို့)

| လုပ်ထားတာ | ရှင်းလင်းချက် |
|---|---|
| **Consent-based** | ဖုန်းရဲ့ camera ကို ဖုန်း browser ကနေပဲ ဖွင့်တယ်။ "စတင်ပါ" နှိပ်ခြင်း + browser permission ခွင့်ပြုခြင်း နှစ်ဆင့် မရှိဘဲ ဘာမှ မဖြစ်ဘူး |
| **App မသွင်း** | ဖုန်းမှာ APK/app မထည့်ရ — ဖုန်းကိုယ်ပိုင် browser ပဲ သုံးတယ်။ ဝှက်ထားတဲ့ background service မရှိ |
| **Viewer ကို localhost ကနေပဲ** | `/viewer`, `/status`, `/live`, `/snapshot` တွေက `127.0.0.1` ကနေမှ ရတယ်။ WiFi ပေါ်က တခြားသူက viewer ကို ဝင်မကြည့်နိုင်ဘူး |
| **Token** | Frame ပို့ဖို့ server run တိုင်း ကျပန်း token တစ်ခု လိုတယ်။ Token မပါရင် `403` |
| **RAM only (live) + on-demand recording** | Live ပုံတွေကို disk မသိမ်းဘူး။ Snapshot ဆွဲမှ၊ ● Record နှိပ်မှ (သို့ auto-record ဖွင့်ထားမှ) ပဲ `recordings/` ထဲ ရေးတယ်။ Server ရပ်လိုက်ရင် live frames အကုန်ပျောက်တယ် |
| **ရပ်လို့ရ** | ဖုန်းပေါ်က ■ ရပ်ပါ / page ပိတ် / screen lock → camera ချက်ချင်းပိတ် |
| **HTTPS** | ဖုန်း browser က camera ကို HTTPS/localhost မှာပဲ ခွင့်ပြုတဲ့အတွက် self-signed cert ကို အလိုအလျောက် ထုတ်ပေးတယ် |
| **စက်တွင်းသာ** | Server က WiFi/LAN ပေါ် bind လုပ်ပေမဲ့ ဖုန်း→PC frame upload နဲ့ PC→ဖုန်း page serve အတွက်ပဲ |

**Threat model (project မှာရေးဖို့):**
- Password ရှိတဲ့ WiFi = same L2 broadcast domain → အဲ့ဒါကြောင့် ကိုယ့် device တွေကို **segmentation (VLAN/guest)** နဲ့ ခွဲထားသင့်တယ်
- ဒီ tool က ကိုယ့် device တွေကိုပဲ ကိုယ်က ကြည့်တဲ့ legitimate use case ကို ပြသပြီး — တစ်ခြားသူ camera ကို ခွင့်မပြုဘဲ ဝင်ကြည့်တာနဲ့ ဘာကွာသလဲဆိုတာ **consent layer** နဲ့ သရုပ်ပြတယ်
- ကာကွယ်ရေး: WPA2/WPA3၊ WPS/UPnP ပိတ်၊ camera/IoT ကို VLAN ခွဲ၊ default password မထား၊ firmware update၊ RTSP/ONVIF မလိုရင်ပိတ်

---

## Troubleshooting

| ပြဿနာ | ဖြေရှင်းနည်း |
|---|---|
| ဖုန်းက URL မပွင့် | PC နဲ့ ဖုန်း same WiFi ဟုတ်လား စစ်ပါ။ PC IP က `192.168.2.66` လား `ifconfig`/System Settings → Network မှာ စစ်ပါ။ macOS firewall Allow ပေးထားလား စစ်ပါ |
| `Camera ဖွင့်မရပါ: Permission denied` | Browser ရဲ့ site settings မှာ Camera permission ကို Allow ပေးပါ၊ page ကို reload လုပ်ပါ |
| `navigator.mediaDevices` မရှိ | Page ကို `https://` နဲ့ ဖွင့်ထားရမယ် (`http://` မရ)။ ဖုန်း browser ဟောင်းရင် Chrome/Safari အသစ်သုံးပါ |
| Certificate warning | Self-signed မို့ ပုံမှန်ပါ — Advanced → Proceed / Visit this website |
| Viewer မှာ tile မပေါ် | ဖုန်းမှာ ▶ စတင်ပါ နှိပ်ပြီးလား၊ status က "ပို့နေသည်" ဖြစ်နေလား စစ်ပါ။ PC viewer page ကို refresh လုပ်ပါ |
| WiFi/hotspot ပြောင်းပြီး မရ | Server ကို Ctrl+C ပြီး ပြန် run ပါ → IP/cert/URL အသစ် ထုတ်ပေးပါမယ် |
| နှေးတယ် / data များတယ် | ဖုန်း camera ဆိုရင် Quality ကို 320×240၊ FPS 2 သို့ 3 ပြောင်းပါ · CCTV ဆိုရင် row က **SD** ခလုတ်နှိပ်ပါ (sub stream) |
| `ffmpeg မရှိပါ` | `brew install ffmpeg` (macOS) / `sudo apt install ffmpeg` (Linux) → server ကို ပြန် run |
| camera row က `stream မရပါ` | ① IP မှန်လား (`ping 192.168.1.64`) ② user/pass မှန်လား (Hikvision/Dahua က default `admin` + device password) ③ HTTP port မဟုတ်ဘဲ RTSP port 554 ဖွင့်ထားလား ④ camera ရဲ့ RTSP ကို enable လုပ်ထားလား (Hikvision: Network → Advanced → Integration Protocol) ⑤ **⟳** နှိပ်ပြီး ပြန်စမ်း |
| row မှာ **`password မှားနေတယ် · 401`** | Camera က user/pass ကို လက်မခံဘူး။ **တစ်ခါတည်း စမ်းပြီး ရပ်ထားပြီ** (အလိုလို ထပ်မစမ်းဘူး) → password မှန်အောင် ရှာပြီး row က **PW** နဲ့ တစ်ကြိမ်တည်း ထည့်ပါ။ Dahua default: `admin` / `admin`, `admin` / `123456`, `admin` / `admin123`, `admin` / `12345` — **တစ်ခုချင်း** စမ်းပါ၊ ၅ ကြိမ်မှားရင် camera က lock လုပ်တယ်။ သေချာဆုံးနည်း — browser မှာ `http://192.168.2.10` ဖွင့်ပြီး login စမ်းကြည့် (Dahua page က "Invalid password" / "Account locked" ဆိုပြီး တိတိကျကျပြတယ်) · camera အောက်ခြေ/ဘေးက sticker မှာလည်း password ရှိတတ်တယ် |
| row မှာ **`camera က account lock လုပ်ထားတယ် · 403`** | မှားတဲ့ password ကို ခဏအတွင်း များစွာ ပို့ထားလို့ Dahua/Hikvision က Mac ရဲ့ IP ကို blacklist လုပ်ထားတာ။ **ဒီ Mac ကနေ ၅–၁၀ မိနစ် ဘာမှ မစမ်းပါနဲ့** (browser ကနေ login စမ်းတာလည်း မလုပ်ပါနဲ့) → ပြီးမှ password မှန်တာကို **PW** နဲ့ **တစ်ကြိမ်တည်း** ထည့်ပါ။ lock မပျက်သေးရင် 403 ထပ်လာမယ် — နောက်ထပ် ၁၀ မိနစ်စောင့်ပါ |
| `server က WiFi/LAN ပေါ်မှာ မရှိပါ` | VPS/cloud server ပေါ်မှာ run နေလို့ — အဲ့ဒါက public IP ဖြစ်လို့ scan မလုပ်အောင် ကာထားတယ်။ အိမ် WiFi ချိတ်ထားတဲ့ Mac ပေါ်မှာ run ပါ (VPS ကနေ စမ်းချင်ရင် `deploy/README-remote.md` နည်းလမ်း ၂/၃) |
| camera တွေ့ပေမယ့် ချိတ်မရ | port scan က 554 မမြင်ရင် (router/AP isolation) — Mac နဲ့ camera တူညီတဲ့ WiFi/SSID ပေါ်မှာ ရှိမရှိ စစ်ပါ။ Guest WiFi မှာ client isolation ဖွင့်ထားတတ်တယ် |
| scan မှာ **device 0 ခု** | ကတ်ထဲက စာကြောင်းကို ကြည့်ပါ — `ping 0 · arp 0 · udp 0 · tcp 0` ဆိုရင် server ကို **Terminal window ထဲမှာ မပေးရသေးတာ** (macOS 15+ က launchd agent ကို Local Network permission မပေးလို့): `./deploy/setup-mac-tunnel.sh` ပြန် run → "MHT Camera server" Terminal window ပွင့်လာမယ် → အဲ့ဒါနဲ့ scan ပြန်လုပ် · `python3 lan_scan.py` (Terminal ကနေ) run ရင် device 49 ခု/ camera 12 ခု မြင်ရမယ် · `ping`/`arp` က 0 မဟုတ်ဘဲ camera မပါရင် camera က တခြား WiFi/subnet ပေါ်မှာ |
| wall မှာ tile တစ်ခုချင်း နှေးတယ် | ကော်လံ ၂ ကိုပြောင်း + ချိတ်ထားတဲ့ camera တွေကို **SD** ပြောင်း · Mac ရဲ့ CPU က ffmpeg ၁ ခုစီ ၁ core ယူတယ် |
| camera IP ပြောင်းသွားပြီး ချိတ်မရ | WiFi စကင်မယ် ပြန်နှိပ် → IP အသစ်နဲ့ row ပေါ်လာ → ချိတ် → row အဟောင်းကို ✕ ဖျက် (နာမည်/အခန်း ပြန်ပေးပါ) |

---

### Cloudflare Tunnel နဲ့ တင်ထားတဲ့ setup (လက်ရှိ live)

`mhtcamera.callmekoko.cv` → Cloudflare Tunnel → **MacBook** ရဲ့ `127.0.0.1:8443` (port 8443 ကို internet မှာ မဖွင့်ထားဘူး)

| အချက် | တန်ဖိုး |
|---|---|
| URL | `https://mhtcamera.callmekoko.cv/viewer` (login → admin Gmail) |
| Server | MacBook · `deploy/run-server.command` (Terminal window ထဲမှာ — launchd `local.mhtcam.server` က စပေးတယ်) · `--bind 127.0.0.1 --public-ip mhtcamera.callmekoko.cv --public-port 443` |
| Tunnel | launchd `local.mhtcam.tunnel` → `cloudflared tunnel run mhtcam-mac` · ingress `mhtcamera.callmekoko.cv → https://127.0.0.1:8443` (`noTLSVerify: true`) |
| အိပ်မသွား | launchd `local.mhtcam.awake` → `caffeinate -i -m -s` |
| စစ်ရန် | `./deploy/setup-mac-tunnel.sh --status` |
| အဟောင်း (VPS) | `/opt/mht-camera` · systemd `owncam.service` — DNS က Mac ကို ညွှန်နေပြီဆိုတော့ ရပ်ထားလို့ရ |

**ဘာကြောင့် viewer ကို tunnel ကနေ မရအောင် ကာထားလဲ:** cloudflared က `127.0.0.1` ကနေ ချိတ်တာမို့ `_local_only()` က tunnel request ကိုပါ localhost လို့ မှားယွင်းယူဆနိုင်တယ်။
ဒါကြောင့် `CF-Connecting-IP` / `CF-Ray` / `Cdn-Loop` header ပါလာရင် local မဟုတ်ဘူးလို့ သတ်မှတ်ထားတယ် → viewer/status/live/config တွေ public ကနေ 403 ပြန်တယ်။

## VPS ပေါ်မှာ run နည်း

Server က Python stdlib ပဲသုံးလို့ VPS ပေါ်မှာ တိုက်ရိုက် run လို့ရတယ်။ ဒါပေမယ့် သတိထားရမယ့်အချက် ၃ ခု ရှိတယ် —

**1) Public IP ကို ပြောပေးရမယ်** (VPS တော်တော်များများက private IP ပဲပြနေတတ်တယ်)
```bash
python3 owncam_server.py --port 8443 --public-ip 203.0.113.10
```
`--public-ip` ပေးထားရင် Phone URL နဲ့ certificate SAN မှာ အဲ့ IP/domain ကို သုံးမယ်။

**2) Viewer ကို SSH tunnel နဲ့ပဲ ဖွင့်ပါ** (viewer/status/live/config က `127.0.0.1` ကနေမှ ရတယ်)
```bash
# ကိုယ့် PC မှာ
ssh -L 8443:127.0.0.1:8443 user@VPS_IP
# ပြီးရင် browser မှာ
https://127.0.0.1:8443/viewer
```

**3) Firewall** — VPS ရဲ့ security group / ufw မှာ TCP 8443 ကို ဖွင့်ထားရမယ်
```bash
sudo ufw allow 8443/tcp
```

**systemd service (နောက်ခံ run ရန်)**
```bash
sudo cp deploy/owncam.service /etc/systemd/system/
sudo nano /etc/systemd/system/owncam.service     # YOUR_PUBLIC_IP / path ကို ပြင်
sudo systemctl daemon-reload && sudo systemctl enable --now owncam
journalctl -u owncam -f                          # Phone URL + token ကြည့်
```

> ⚠️ VPS က internet ပေါ်မှာ ရှိတာမို့ token ကို ခိုင်မာတဲ့ တစ်ခု သတ်မှတ်ပါ (`--token ...`)။
> `http://` မဟုတ်ဘဲ `https://` ပဲ သုံးပါ။ 8443 ကို ကမ္ဘာလုံးအတွက် ဖွင့်ထားချင်မရှိရင်
> security group မှာ ကိုယ့် IP / ဖုန်း IP ကိုပဲ allow လုပ်ပါ။

## Options

```bash
python3 owncam_server.py --port 8443              # port ပြောင်း
python3 owncam_server.py --token mysecret         # token ကို ကိုယ်တိုင်သတ်မှတ်
python3 owncam_server.py --motion-threshold 0.03  # motion အာရုံခံနိုင်စွမ်း (default 0.02; နည်းရင် ပိုထိခိုက်လွယ်)
```

## Motion / Recording သုံးနည်း (demo အတွက်)

1. ဖုန်း camera ကို စတင်ပါ → viewer မှာ tile ပေါ်လာပါမယ်
2. ဖုန်းရဲ့ camera ရှေ့မှာ လက်ယမ်းကြည့်ပါ → tile ဘောင်လိမ္မော်တက်လာပြီး `● MOTION` လင်းလာပါမယ် (phone page က Motion bar လည်း ရွေ့လာပါမယ်)
3. **🔔 Sound** ကိုနှိပ်ထားရင် motion တစ်ခါစဖြစ်တိုင်း beep မြည်ပါမယ်
4. **● Record** နှိပ်ပြီး ခဏနေရင် **■ Stop recording** နှိပ်ပါ → အောက်က Recordings list မှာ ဖိုင်ပေါ်လာပါမယ် → **⬇ Download** ဆွဲပြီး VLC နဲ့ဖွင့်ကြည့်ပါ
5. **auto on motion** ကို အမှန်ခြစ်ထားရင် — လက်ယမ်းလိုက်တာနဲ့ recording အလိုအလျောက်စပြီး ၆ စက္ကန့်ငြိမ်သွားရင် ရပ်သွားပါမယ် (recordings list မှာ `-motion.avi` ဆိုတဲ့အမည်နဲ့ ပေါ်လာပါမယ်)

---

## Repo အကြောင်း / တခြား AI နဲ့ ဆက်ပြီး edit လုပ်နည်း

- **Repo:** `mht-camera` — OwnCam v2 (consent-based phone camera viewer)
- **Entry points**
  - `owncam_server.py` — backend (Python 3 standard library ပဲ၊ third-party package မလို) — HTTP/HTTPS server, `/frame` upload, MJPEG stream, motion/auto-record logic, `AviWriter` (MJPEG AVI), `Recorder`, `janitor` thread
  - `static/phone.html` — ဖုန်း browser page (getUserMedia, canvas frame-diff motion, torch/zoom, POST `/frame`)
  - `static/viewer.html` — PC viewer (localhost only; `/status` poll, MJPEG `<img>`, motion badge/sound, Record buttons, recordings list)
- **Endpoints**
  - `POST /frame?id=&t=&w=&h=&motion=` (token required, phone → PC)
  - `GET /status`, `GET /live?id=`, `GET /snapshot?id=`, `GET /recordings/<name>.avi` (localhost only)
  - `POST /record?id=&action=start|stop`, `POST /autorecord?id=&enabled=1|0` (localhost only)
- **Design constraints (ပြောင်းလဲရင် မဖျက်သင့်တဲ့အချက်များ)**
  1. Camera ကို ဖုန်း browser ကနေပဲ ဖွင့်ရမယ် (consent + permission prompt) — hidden capture မလုပ်ရ
  2. Viewer/status/record/snapshot endpoints ကို `127.0.0.1` ကနေပဲ ခွင့်ပြုရမယ် (`VIEWER_ALLOWED`)
  3. `/frame` ကို per-run token နဲ့ ကာကွယ်ရမယ်
  4. HTTPS လိုရမယ် (ဖုန်း browser က getUserMedia ကို HTTPS/localhost မှာပဲခွင့်ပြု) — cert ကို `certs/` ထဲ အလိုအလျောက်ထုတ်၊ git မတင်ရ
  5. `certs/`, `recordings/`, `__pycache__/` တွေကို commit မလုပ်ရ (`.gitignore` ထဲထည့်ထား)
- **တခြား AI (ChatGPT / Claude / Cursor / WorkBuddy …) နဲ့ edit လုပ်နည်း**
  1. Repo link ကို အဲ့ AI ဆီ ပေးပြီး "ဒီ repo ကို ဖတ်ပြီး … ထပ်ထည့်ပေးပါ" လို့ ခိုင်းပါ
  2. ဒီ README ထဲမှာ architecture, endpoints, constraints အားလုံးရှိလို့ AI က context ပြည့်ပြည့်စုံစုံ ရပါတယ်
  3. Edit ပြီးတိုင်း စစ်ရန်:
     ```bash
     python3 -m py_compile owncam_server.py
     # static/*.html ထဲက <script> ကို node --check နဲ့ စစ်နိုင်
     python3 owncam_server.py --port 8443   # ဖွင့်ပြီး viewer/phone page စမ်း
     ```
