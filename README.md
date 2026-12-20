# MHT Cam — WiFi CCTV Viewer

Single-file Python app that finds IP cameras on your LAN and shows them live in the browser.
No pip installs, no build step, no cloud. Python stdlib + `ffmpeg` for the RTSP decode.

```
[ browser ]  ── HTTPS ──▶  mhtcam.py  ── ffmpeg -rtsp_transport tcp ──▶  camera :554
                                │
                                ├─ scan: TCP sweep + ARP + ONVIF WS-Discovery
                                └─ newest JPEG kept in RAM ─▶ MJPEG stream to the wall
```

## Quick start

```bash
python3 mhtcam.py                 # https://<your-ip>:8443  (self-signed cert)
# or
./start.sh
```

1. Terminal prints the URL and the **admin password** (generated once, saved in `data/admin.pass`).
2. Open `https://<your-ip>:8443/` → browser warns about the self-signed cert → *Advanced → Proceed*.
3. Log in → **Scan WiFi** → the app already sweeps your subnet on boot.
4. Found cameras appear with a small connect form: `user` (default `admin`), `password`, optional name → **ချိတ်မယ်**.
   No password? Tick **🔓 လော့ဂ်အင် မလိုဘဲ စမ်းမယ်** (or press the 🔓 button on a scan result) — the app checks whether that camera streams *without* authentication (anonymous RTSP or an open HTTP snapshot/MJPEG URL) and connects straight away if it does.
5. The camera shows up on the wall. Click a tile for the large view (snapshot, HD/SD, fullscreen, rename, delete).

Requirements: Python 3.9+ (tested on 3.13), `ffmpeg` for RTSP cameras (`brew install ffmpeg`), `openssl` for the
certificate (built into macOS/Linux; if missing the server falls back to HTTP).

## What it does

| Part | How |
|---|---|
| **Discovery** | ONVIF WS-Discovery (multicast, filtered to the scan subnet) + parallel TCP connect sweep over 254 hosts × 10 camera ports (80, 81, 88, 554, 8000, 8001, 8080, 8554, 37777, 34567) + ARP table for MAC/vendor. No root, no ICMP/ping subprocesses. |
| **Fingerprint** | HTTP `GET /` (status, `Server`, `<title>`, `WWW-Authenticate` realm) + RTSP `OPTIONS` (status, `Server`). Score-based classification: camera / router / phone / printer / computer. |
| **Vendors** | OUI table + banners for Hikvision, Dahua, XMEye, Axis, Reolink, Uniview, Vivotek, TP-Link, Espressif, generic Live555. |
| **Connecting** | ffmpeg pulls RTSP over TCP, scales to max 1280 px wide at 8 fps, encodes MJPEG on stdout. Frames are parsed in-process; only the newest JPEG is kept in RAM. |
| **No-password cameras** | **🔓 anonymous mode**: probes the camera's candidate RTSP paths with an empty username/password (`DESCRIBE` → `200` means open; `401/403` stops at once) and also tries common open HTTP endpoints (`/snapshot.jpg`, `/image/jpeg.cgi`, `/mjpg/video.mjpg`, `/videostream.cgi`, `/tmpfs/auto.jpg`, …). An open RTSP URL goes through ffmpeg as usual; an open HTTP JPEG/MJPEG endpoint is polled in-process (no ffmpeg). Only cameras that are *configured* to serve without login connect this way — a camera that answers `401/403` is reported as requiring a login and is not touched again. |
| **Candidate paths** | Vendor-ordered RTSP paths (main and sub stream): Hikvision `/Streaming/Channels/101|102`, Dahua `/cam/realmonitor?channel=1&subtype=0|1`, XMEye `/user=…&password=…&channel=1&stream=0|1.sdp?`, generic `/live/ch0`, `/h264/ch1/main/av_stream`, `/stream1`, `/1`, `/onvif1`, … Wrong path → tries the next one. **401/403 → stops immediately**, never walks passwords into a camera that locks accounts. |
| **Streaming** | `GET /api/stream/<id>` → `multipart/x-mixed-replace` MJPEG; last frame resent every 5 s so proxies don't time out. `GET /api/snapshot/<id>` → latest JPEG (`?dl=1` downloads). |
| **State** | Per camera: `connecting` / `live` / `offline` (retrying with backoff) / `auth` (wrong password, 60–300 s cool-down) / `error` (path or ffmpeg problem). |
| **Persistence** | `data/cams.json` (0600): name, room, vendor, quality, and **sealed** user/password/custom URL (`enc1:` = HMAC-SHA256 keystream + tag, key derived from `data/secret.key`). Saved cameras auto-reconnect on boot. |
| **UI** | Embedded single page (no external assets): sidebar camera list, responsive wall, focus view with snapshot / HD↔SD / fullscreen / rename / delete / reconnect-with-new-password, scan sheet with inline connect form, manual add form, toasts. Dark theme, Burmese labels. |

## CLI

```
python3 mhtcam.py [--port 8443] [--bind 0.0.0.0] [--http] [--password PW]
                  [--subnet 192.168.1.0/24] [--data-dir DIR] [--selftest] [--version]
```

- `--http` — plain HTTP (viewer works; cookie drops the `Secure` flag).
- `--password` — override the stored admin password (not written to disk).
- `--subnet` — scan target; must be private IPv4, `/22` or narrower. Default: interface of the default route + its real netmask (capped at `/22`). Env: `MHTCAM_SUBNET`.
- `--data-dir` — where `cert.pem`, `key.pem`, `secret.key`, `admin.pass`, `cams.json` live (default `./data`). Env: `MHTCAM_DATA`.
- `--selftest` — 19 built-in checks (sealing, tamper rejection, URL guard, sessions, candidate ordering, JPEG parser, classifier, ffmpeg error mapping).

## API (all JSON unless noted; `X-Mhtcam: 1` header required on POST/PATCH/DELETE)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/login` `{password}` | Sets `mhtcam_session` cookie (HMAC, 7 days, HttpOnly, SameSite=Lax, Secure on HTTPS). 8 wrong tries → 60 s lock per client IP. |
| POST | `/api/logout` | Clears the cookie. |
| GET | `/api/status` | version, ffmpeg/tls flags, subnet, cameras with live state, scan summary, last events. |
| GET / POST | `/api/scan` | Read scan state (`running`, `stage`, `progress`, `found[]`) / start a scan. |
| POST | `/api/cams` | Add or replace a camera: `{ip, user, pass, vendor, quality, name, room, path?, url?}`. Add `"anonymous": true` to connect without a password (fails with 404 + a message if the camera asks for login). |
| PATCH | `/api/cams/<id>` | Rename / change room / switch `quality` (`main`↔`sub`, restarts the worker). |
| DELETE | `/api/cams/<id>` | Stop worker, remove from registry. |
| POST | `/api/cams/<id>/reconnect` | Restart worker; optional `{user, pass}` updates credentials. |
| GET | `/api/stream/<id>` | MJPEG stream. |
| GET | `/api/snapshot/<id>` | Latest JPEG (`?dl=1` → attachment). |

## Security

- Everything except `/login` and `/api/login` requires a valid session cookie; no localhost bypass.
- Passwords are compared with `hmac.compare_digest`; session tokens are HMAC-SHA256 signed and expiry-checked.
- CSRF: mutating API calls require the `X-Mhtcam: 1` header (a cross-site form cannot set it) in addition to `SameSite=Lax`.
- SSRF guard: camera URLs and IPs must be private/loopback/link-local; cloud metadata addresses (`169.254.169.254`, `100.100.100.200`, …) are rejected explicitly; non-rtsp/http schemes rejected.
- `X-Forwarded-For` / `CF-Connecting-IP` are only trusted when the TCP peer is loopback (tunnel/reverse proxy).
- Camera credentials are sealed at rest; API responses only ever show `rtsp://user:***@…`.
- Auth failures: one attempt per credential; 401 → 60 s cool-down, 403 → 300 s, 3 fails in 10 min → 300 s. No candidate-path walking after an auth error.
- TLS 1.2+; handshake runs in the connection's worker thread so a stalled client cannot block the accept loop; `request_queue_size = 128` for wall views with many parallel MJPEG sockets.
- Responses carry `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, and a CSP on HTML pages. `Server` header hides the Python version.

## Files created at runtime

```
data/
  cert.pem, key.pem, cert.ips   self-signed HTTPS cert (regenerated when the LAN IP changes)
  secret.key                    per-install key for sealing + sessions (0600)
  admin.pass                    generated admin password (0600)
  cams.json                     saved cameras, credentials sealed (0600)
```

## Limits

- RTSP over TCP only (UDP-only cameras are rare; most support TCP).
- One camera per IP; cameras behind a VLAN the host cannot reach are not discovered — pass `--subnet` from a host on that VLAN.
- No recording or motion detection in this version — live view, wall, snapshots only.
- Anonymous mode only works on cameras that are already configured to stream without authentication (empty credentials / "no auth" enabled). It cannot and does not bypass a camera that asks for a password (`401/403`); for your own locked camera use the default credentials from its label/manual or hold the reset button ~10 s to factory-reset it.
- Anonymous HTTP snapshot mode polls at ~2 fps (JPEG endpoint speed) rather than ffmpeg's 8 fps; anonymous RTSP runs at the normal 8 fps.
- The self-signed certificate triggers a browser warning once per device.
- Tested against a synthetic RTSP 401 server, an HTTP MP4 source, and loopback scans; not yet against physical cameras — verify on your own hardware.

Run it only on networks and cameras you own or are authorised to access.
