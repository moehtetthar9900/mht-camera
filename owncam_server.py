#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OwnCam — consent-based viewer for YOUR OWN phones' cameras on YOUR OWN WiFi
==========================================================================
How it works (and why it is safe):

  * The PC runs this small HTTPS server.
  * Each of your phones opens a web page served by this PC (no app install).
  * On the phone you tap "Start" and the BROWSER asks for camera permission.
    Nothing is captured until you explicitly allow it, and it stops the
    moment you tap "Stop" or close the page.
  * The phone page pushes JPEG frames to this PC over your local network.
  * On the PC you open the viewer (localhost only) and see live tiles.

Features (v3)
-------------
  - Multi-phone live view (MJPEG tiles), snapshot, fullscreen
  - Motion detection computed ON THE PHONE (canvas frame-diff) -> motion badge,
    sound alert, motion counter
  - Recording to Motion-JPEG AVI on the PC (manual start/stop per phone,
    plus "auto record on motion")
  - Phone-side torch & zoom when the browser/camera supports it
  - Motion snapshots saved to snapshots/ (throttled), event log, and a
    runtime-adjustable motion sensitivity + snapshot toggle from the viewer

Design choices that keep it legitimate:
  - Only the phone's own browser can capture its camera (getUserMedia),
    so the phone owner is always in control and sees the permission prompt.
  - The viewer / status / snapshot / live / record / recordings endpoints
    only answer to 127.0.0.1 (the PC itself).
  - Pushing frames requires a random per-run token printed by this server.
  - Live frames are kept in RAM only; recordings are written ONLY to the
    local recordings/ folder on the PC and only while you press Record
    (or enable auto-record on motion).

Usage:
    python3 owncam_server.py                # prints phone URL + viewer URL
    python3 owncam_server.py --port 8443
    python3 owncam_server.py --token SECRET
"""

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, quote, unquote
import urllib.parse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
try:
    import lan_scan
except Exception:                      # pragma: no cover - lan_scan.py missing
    lan_scan = None

STATIC_DIR = os.path.join(BASE_DIR, "static")
CERT_DIR = os.path.join(BASE_DIR, "certs")
RECORD_DIR = os.path.join(BASE_DIR, "recordings")
SNAP_DIR = os.path.join(BASE_DIR, "snapshots")
CCTV_FILE = os.path.join(BASE_DIR, "cctv.json")
FFMPEG = shutil.which("ffmpeg")

MAX_FRAME_BYTES = 6 * 1024 * 1024
DEVICE_STALE_SEC = 30.0
DEVICE_FORGET_SEC = 600.0
VIEWER_ALLOWED = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

CCTV_FPS = 4               # fps pulled from an RTSP camera
CCTV_HEIGHT = 360          # scale height (width keeps aspect)
CCTV_NET = "CCTV"          # viewer groups CCTV cameras under this chip

MOTION_THRESH = 0.02      # phone sends 0..1 mean abs frame diff
MOTION_HOLD_SEC = 3.0     # keep "motion" badge lit this long after last motion
AUTO_STOP_SEC = 6.0       # motion-triggered recording stops after this much quiet
REC_STALE_SEC = 8.0       # stop recording if phone stops sending frames
SNAP_COOLDOWN_SEC = 5.0   # min gap between motion snapshots for one device
SNAP_KEEP = 120           # keep this many motion snapshots on disk
EVENT_KEEP = 200          # in-memory event log length

CONFIG = {"snap_on_motion": True}

ADMIN_PASS = ""            # set in main() (--admin-pass or generated, persisted)
SESSION_KEY = b""          # HMAC key for session cookies
SESSION_TTL = 7 * 86400    # 7 days
COOKIE_NAME = "owncam_session"
LOGIN_FAILS = {}           # ip -> [count, locked_until]
FIREBASE = None            # dict from firebase.json, or None
ADMINS = set()             # allowed Google emails (lowercase)
TOKEN_CACHE = {}           # sha256(idToken) -> (email, expires_at)

LOCK = threading.Lock()
DEVICES = {}              # id -> state dict
EVENTS = []               # newest last: {t, kind, id, note}
TOKEN = ""                # set in main()

CCTV = {}                 # did -> {"id","ip","name","vendor","url","urls":[...]}
CAMS = {}                 # did -> RtspCam worker
SCAN = {"running": False, "stage": "", "progress": 0, "found": [], "error": "",
        "at": 0.0, "subnet": "", "count": 0, "diag": {}, "hint": ""}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def load_firebase_config():
    """Read firebase.json (Web SDK config + admin email allowlist)."""
    path = os.path.join(BASE_DIR, "firebase.json")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return None, set()
    admins = {e.strip().lower() for e in (cfg.get("admins") or []) if e.strip()}
    if not cfg.get("apiKey") or not cfg.get("projectId") or not admins:
        return None, admins
    return cfg, admins


def verify_firebase_token(id_token):
    """Verify a Firebase ID token with the Identity Toolkit lookup endpoint.

    Returns (email, None) on success or (None, reason). No extra dependencies:
    the lookup endpoint validates the signature/expiry on Google's side.
    """
    if not FIREBASE or not id_token or len(id_token) > 4096:
        return None, "auth not configured"
    digest = hashlib.sha256(id_token.encode()).hexdigest()
    hit = TOKEN_CACHE.get(digest)
    if hit and hit[1] > time.time():
        return hit[0], None

    url = ("https://identitytoolkit.googleapis.com/v1/accounts:lookup?key="
           + urllib.parse.quote(FIREBASE["apiKey"]))
    req = urllib.request.Request(
        url,
        data=json.dumps({"idToken": id_token}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            payload = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            payload = json.load(e)
            msg = payload.get("error", {}).get("message", "invalid token")
        except Exception:
            msg = "invalid token"
        return None, msg
    except (urllib.error.URLError, OSError, ValueError):
        return None, "cannot reach firebase"

    users = payload.get("users") or []
    if not users:
        return None, "no user"
    u = users[0]
    email = (u.get("email") or "").strip().lower()
    if not email or not u.get("emailVerified", False):
        return None, "email not verified"
    TOKEN_CACHE[digest] = (email, time.time() + 300)
    return email, None


def load_session_key():
    """Persistent HMAC key so logins survive a server restart."""
    os.makedirs(CERT_DIR, exist_ok=True)
    path = os.path.join(CERT_DIR, "session.key")
    try:
        with open(path, "rb") as f:
            k = f.read()
        if len(k) >= 32:
            return k
    except OSError:
        pass
    k = secrets.token_bytes(32)
    try:
        with open(path, "wb") as f:
            f.write(k)
        os.chmod(path, 0o600)
    except OSError:
        pass
    return k


def make_session(ttl=SESSION_TTL):
    exp = int(time.time()) + ttl
    payload = f"v1.{exp}"
    sig = hmac.new(SESSION_KEY, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def check_session(token):
    try:
        ver, exp, sig = (token or "").split(".")
    except ValueError:
        return False
    payload = f"{ver}.{exp}"
    good = hmac.new(SESSION_KEY, payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good):
        return False
    try:
        return int(exp) > time.time()
    except ValueError:
        return False


def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def san_entry(host):
    """IP -> IP:1.2.3.4, anything else -> DNS:hostname."""
    try:
        socket.inet_aton(host)
        return f"IP:{host}"
    except OSError:
        return f"DNS:{host}"


def ensure_cert(ips):
    """Create a self-signed certificate (with IP SANs) using openssl."""
    os.makedirs(CERT_DIR, exist_ok=True)
    cert = os.path.join(CERT_DIR, "cert.pem")
    key = os.path.join(CERT_DIR, "key.pem")
    meta = os.path.join(CERT_DIR, "ips.txt")
    want = ",".join(sorted(set(ips)))
    have_meta = ""
    if os.path.exists(meta):
        try:
            have_meta = open(meta, encoding="utf-8").read().strip()
        except OSError:
            have_meta = ""
    # regenerate if the PC's IP changed (e.g. switched to a phone hotspot)
    if os.path.exists(cert) and os.path.exists(key) and have_meta == want:
        return cert, key
    san = ",".join([san_entry(h) for h in ips] + ["DNS:localhost"])
    base = [
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", key, "-out", cert, "-days", "825", "-subj", "/CN=owncam.local",
    ]
    for extra in (["-addext", f"subjectAltName={san}"], []):
        try:
            r = subprocess.run(base + extra, capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                try:
                    open(meta, "w", encoding="utf-8").write(want)
                except OSError:
                    pass
                return cert, key
        except (OSError, subprocess.SubprocessError):
            break
    raise RuntimeError("openssl is required to create the HTTPS certificate")


def clean_id(raw):
    s = "".join(c for c in (raw or "") if c.isalnum() or c in "-_.")
    return (s or "phone")[:24]


def to_float(raw, default=0.0, lo=0.0, hi=1.0):
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


# --------------------------------------------------------------------------
# Motion-JPEG AVI writer (pure stdlib)
# --------------------------------------------------------------------------
class AviWriter:
    """Minimal AVI (RIFF) writer with one MJPG video stream."""

    def __init__(self, path, width, height, fps=5):
        self.path = path
        self.width, self.height, self.fps = int(width), int(height), max(1, int(fps))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.f = open(path, "wb")
        self.frames = 0
        self.max_frame = 0
        self.idx = []              # (offset_from_movi_fourcc, size)
        self.closed = False
        self._write_headers()

    def _write_headers(self):
        f = self.f
        self.riff_pos = f.tell()
        f.write(b"RIFF" + b"\x00\x00\x00\x00" + b"AVI ")

        # ---- hdrl ----
        hdrl_payload = 4 + (8 + 56) + (8 + 4 + (8 + 56) + (8 + 40))
        f.write(b"LIST" + struct.pack("<I", hdrl_payload) + b"hdrl")

        # avih (56 bytes)
        f.write(b"avih" + struct.pack("<I", 56))
        self.avih_data = f.tell()
        f.write(struct.pack(
            "<IIIIIIIIII",
            int(1_000_000 / self.fps),  # dwMicroSecPerFrame
            0, 0, 0x10,                 # maxBytesPerSec, padding, flags(HASINDEX)
            0, 0, 1,                    # totalFrames(patch), initialFrames, streams
            0,                          # suggestedBufferSize(patch)
            self.width, self.height,
        ) + b"\x00" * 16)

        # strl
        f.write(b"LIST" + struct.pack("<I", 4 + 8 + 56 + 8 + 40) + b"strl")
        f.write(b"strh" + struct.pack("<I", 56))
        self.strh_data = f.tell()
        f.write(b"vids" + b"MJPG")                      # fccType, fccHandler
        f.write(struct.pack("<I", 0))                   # dwFlags
        f.write(struct.pack("<HH", 0, 0))               # wPriority, wLanguage
        f.write(struct.pack("<I", 0))                   # dwInitialFrames
        f.write(struct.pack("<I", 1))                   # dwScale
        f.write(struct.pack("<I", self.fps))            # dwRate
        f.write(struct.pack("<I", 0))                   # dwStart
        f.write(struct.pack("<I", 0))                   # dwLength (patch)
        f.write(struct.pack("<I", 0))                   # dwSuggestedBufferSize (patch)
        f.write(struct.pack("<i", -1))                  # dwQuality
        f.write(struct.pack("<I", 0))                   # dwSampleSize
        f.write(struct.pack("<hhhh", 0, 0, self.width, self.height))

        # strf (BITMAPINFOHEADER, 40 bytes)
        f.write(b"strf" + struct.pack("<I", 40))
        f.write(struct.pack("<I", 40))
        f.write(struct.pack("<ii", self.width, self.height))
        f.write(struct.pack("<HH", 1, 24))
        f.write(b"MJPG")
        f.write(struct.pack("<I", self.width * self.height * 3))
        f.write(struct.pack("<iiii", 0, 0, 0, 0))

        # ---- movi ----
        self.movi_pos = f.tell()
        f.write(b"LIST" + b"\x00\x00\x00\x00" + b"movi")

    def add(self, jpeg):
        if self.closed:
            return
        pos = self.f.tell()
        self.f.write(b"00dc" + struct.pack("<I", len(jpeg)))
        self.f.write(jpeg)
        if len(jpeg) & 1:
            self.f.write(b"\x00")
        self.idx.append((pos - (self.movi_pos + 8), len(jpeg)))
        self.frames += 1
        self.max_frame = max(self.max_frame, len(jpeg))

    def close(self):
        if self.closed:
            return
        f = self.f
        movi_end = f.tell()
        movi_size = movi_end - (self.movi_pos + 8)

        f.write(b"idx1" + struct.pack("<I", 16 * len(self.idx)))
        for off, size in self.idx:
            f.write(b"00dc" + struct.pack("<III", 0x10, off, size))
        file_end = f.tell()

        # patch sizes / counters
        f.seek(self.riff_pos + 4)
        f.write(struct.pack("<I", file_end - self.riff_pos - 8))
        f.seek(self.movi_pos + 4)
        f.write(struct.pack("<I", movi_size))
        f.seek(self.avih_data + 16)
        f.write(struct.pack("<I", self.frames))
        f.seek(self.avih_data + 28)
        f.write(struct.pack("<I", self.max_frame))
        f.seek(self.strh_data + 32)
        f.write(struct.pack("<I", self.frames))
        f.seek(self.strh_data + 36)
        f.write(struct.pack("<I", self.max_frame))
        f.close()
        self.closed = True


class Recorder:
    """One active recording for one phone."""

    def __init__(self, did, w, h, fps, tag):
        self.did = did
        self.tag = tag                      # "manual" | "motion"
        self.started = time.time()
        self.last_seq = -1
        self.name = f"{did}-{time.strftime('%Y%m%d-%H%M%S')}-{tag}.avi"
        w = max(16, int(w or 640)) & ~1      # even dimensions keep MJPG decoders happy
        h = max(16, int(h or 480)) & ~1
        fps = max(1, min(15, int(round(fps or 5))))
        self.avi = AviWriter(os.path.join(RECORD_DIR, self.name), w, h, fps)

    def feed(self, jpeg, seq):
        if seq != self.last_seq:
            self.last_seq = seq
            self.avi.add(jpeg)

    def info(self):
        return {
            "name": self.name,
            "tag": self.tag,
            "frames": self.avi.frames,
            "seconds": round(time.time() - self.started, 1),
        }

    def stop(self):
        frames = self.avi.frames
        self.avi.close()
        if frames == 0:
            try:
                os.remove(self.avi.path)
            except OSError:
                pass
            return None
        return {
            "name": self.name,
            "tag": self.tag,
            "frames": frames,
            "seconds": round(time.time() - self.started, 1),
        }


def list_recordings():
    out = []
    if os.path.isdir(RECORD_DIR):
        for name in os.listdir(RECORD_DIR):
            if not name.endswith(".avi"):
                continue
            p = os.path.join(RECORD_DIR, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({
                "name": name,
                "size": st.st_size,
                "mtime": int(st.st_mtime),
                "url": "/recordings/" + quote(name),
            })
    out.sort(key=lambda r: -r["mtime"])
    return out[:100]


def log_event(kind, did, note=""):
    """Append to the in-memory event log (caller already holds LOCK)."""
    EVENTS.append({"t": round(time.time(), 1), "kind": kind, "id": did, "note": str(note)[:80]})
    if len(EVENTS) > EVENT_KEEP:
        del EVENTS[: len(EVENTS) - EVENT_KEEP]


def list_snapshots():
    out = []
    if os.path.isdir(SNAP_DIR):
        for name in os.listdir(SNAP_DIR):
            if not name.endswith(".jpg"):
                continue
            p = os.path.join(SNAP_DIR, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({
                "name": name,
                "size": st.st_size,
                "mtime": int(st.st_mtime),
                "url": "/snapshots/" + quote(name),
            })
    out.sort(key=lambda r: -r["mtime"])
    return out


def prune_snapshots():
    """Keep only the newest SNAP_KEEP files (caller already holds LOCK)."""
    files = list_snapshots()
    for r in files[SNAP_KEEP:]:
        try:
            os.remove(os.path.join(SNAP_DIR, r["name"]))
        except OSError:
            pass


def save_motion_snapshot(did, jpeg):
    """Write one JPEG to snapshots/ and log it (caller already holds LOCK)."""
    os.makedirs(SNAP_DIR, exist_ok=True)
    name = f"{did}-{time.strftime('%Y%m%d-%H%M%S')}-motion.jpg"
    path = os.path.join(SNAP_DIR, name)
    n = 1
    while os.path.exists(path):
        name = f"{did}-{time.strftime('%Y%m%d-%H%M%S')}-motion-{n}.jpg"
        path = os.path.join(SNAP_DIR, name)
        n += 1
    try:
        with open(path, "wb") as f:
            f.write(jpeg)
    except OSError as e:
        sys.stderr.write(f"[!] snapshot write failed: {e}\n")
        return None
    prune_snapshots()
    return name


def clean_label(raw):
    """Human label from the phone (WiFi name / room name). Safe chars only."""
    txt = re.sub(r"[^\w \-.'()&]", "", str(raw or ""), flags=re.UNICODE)
    return txt.strip()[:40]


def wifi_current():
    """Current WiFi SSID — only possible when this server runs on the WiFi host."""
    if sys.platform == "darwin":
        for dev in ("en0", "en1"):
            try:
                out = subprocess.run(["networksetup", "-getairportnetwork", dev],
                                     capture_output=True, text=True, timeout=4).stdout
                m = re.search(r"Current Wi-Fi Network:\s*(.+)", out)
                if m:
                    return {"ok": True, "ssid": m.group(1).strip(), "via": "networksetup"}
            except Exception:
                pass
        return {"ok": False, "error": "no airport interface found"}
    # Linux: NetworkManager if present
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"],
                             capture_output=True, text=True, timeout=4).stdout
        for line in out.splitlines():
            if line.startswith("yes:"):
                return {"ok": True, "ssid": line.split(":", 1)[1].strip(), "via": "nmcli"}
    except Exception:
        pass
    try:
        out = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=3).stdout.strip()
        if out:
            return {"ok": True, "ssid": out, "via": "iwgetid"}
    except Exception:
        pass
    return {"ok": False, "error": "no wifi tool on this host"}


def wifi_scan():
    """Nearby SSIDs — again only from the host that owns the WiFi radio."""
    names = []
    via = ""
    if sys.platform == "darwin":
        for cmd in (["/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport", "-s"],
                    ["wdutil", "scan"]):
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=8).stdout
                for line in out.splitlines()[1:]:
                    parts = line.split()
                    if parts and parts[0] not in names and not parts[0].startswith("PHY"):
                        names.append(parts[0])
                if names:
                    via = cmd[0].split("/")[-1]
                    break
            except Exception:
                continue
    else:
        for cmd, sep in ((["nmcli", "-t", "-f", "SSID", "dev", "wifi", "list", "--rescan", "yes"], None),
                         (["iwlist", "scan"], "ESSID:")):
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
                if sep:
                    for m in re.finditer(r'ESSID:"([^"]+)"', out):
                        if m.group(1) and m.group(1) not in names:
                            names.append(m.group(1))
                else:
                    for line in out.splitlines():
                        n = line.strip()
                        if n and n != "--" and n not in names:
                            names.append(n)
                if names:
                    via = cmd[0]
                    break
            except Exception:
                continue
    if not names:
        return {"ok": False, "error": "wifi scan not available on this host", "ssids": []}
    return {"ok": True, "ssids": names[:25], "via": via}


def lan_probe(ip, ssid=""):
    """Best-effort check of a router from wherever this server runs.

    From a VPS the router is unreachable (it is on a private LAN) — the answer
    says so instead of pretending. When the server runs on the LAN itself the
    probe reports open web ports and the ARP table it can see.
    """
    out = {"ok": True, "ip": ip, "reachable": False, "open_ports": [],
           "arp": [], "lan_side": False, "server_ip": get_local_ip(), "ssid": ssid}
    local = out["server_ip"]
    out["lan_side"] = local.startswith(("192.168.", "10.", "172.16.", "172.17.", "172.18.",
                                        "172.19.", "172.2", "172.30.", "172.31.", "127."))
    for port in (80, 443, 8080, 8443):
        try:
            with socket.create_connection((ip, port), timeout=1.0):
                out["open_ports"].append(port)
                out["reachable"] = True
        except OSError:
            pass
    # neighbours the OS already knows about
    try:
        if os.path.exists("/proc/net/arp"):
            with open("/proc/net/arp") as f:
                for line in f.read().splitlines()[1:]:
                    parts = line.split()
                    if len(parts) >= 4 and parts[3] != "00:00:00:00:00:00":
                        out["arp"].append({"ip": parts[0], "mac": parts[3]})
        else:
            raw = subprocess.run(["arp", "-an"], capture_output=True, text=True, timeout=3).stdout
            for m in re.finditer(r"\((\d+\.\d+\.\d+\.\d+)\) at ([0-9a-f:]+)", raw):
                out["arp"].append({"ip": m.group(1), "mac": m.group(2)})
    except Exception:
        pass
    out["arp"] = out["arp"][:40]
    return out


def new_device(did, kind="phone"):
    return {
        "id": did, "seq": 0, "frames": 0, "recent": [],
        "jpeg": None, "last": 0.0, "w": 0, "h": 0, "fps": 0.0,
        "motion": 0.0, "motion_ts": 0.0, "last_motion": 0.0, "motion_events": 0,
        "rec": None, "auto_record": False, "last_recording": None,
        "last_snap": 0.0, "snapshots": 0,
        "net": "", "ip": "", "joined": time.time(),
        "kind": kind, "vendor": "", "rtsp": "",
        "label": "", "room": "",
    }


def sanitize_device(d):
    now = time.time()
    recent = d["recent"]
    fps = d["fps"]
    if len(recent) >= 2:
        span = recent[-1] - recent[0]
        if span > 0:
            fps = round((len(recent) - 1) / span, 1)
    rec = d["rec"]
    return {
        "id": d["id"],
        "w": d["w"],
        "h": d["h"],
        "frames": d["frames"],
        "fps": fps,
        "online": (now - d["last"]) < DEVICE_STALE_SEC,
        "last_seen_ago": round(now - d["last"], 1),
        "motion": round(d["motion"], 3),
        "motion_recent": (now - d["motion_ts"]) < MOTION_HOLD_SEC and (now - d["last"]) < DEVICE_STALE_SEC,
        "motion_events": d["motion_events"],
        "auto_record": d["auto_record"],
        "snapshots": d["snapshots"],
        "recording": rec.info() if rec else None,
        "last_recording": d["last_recording"],
        "net": d.get("net") or "",
        "ip": d.get("ip") or "",
        "kind": d.get("kind") or "phone",
        "vendor": d.get("vendor") or "",
        "rtsp": d.get("rtsp") or "",
        "name": d.get("label") or "",
        "room": d.get("room") or "",
    }


# --------------------------------------------------------------------------
# Background janitor: stop recordings when the phone goes quiet / offline
# --------------------------------------------------------------------------
def janitor():
    while True:
        time.sleep(1.0)
        now = time.time()
        with LOCK:
            for d in DEVICES.values():
                rec = d["rec"]
                if not rec:
                    continue
                stale = (now - d["last"]) > REC_STALE_SEC
                quiet = rec.tag == "motion" and (now - d["last_motion"]) > AUTO_STOP_SEC
                if stale or quiet:
                    d["last_recording"] = rec.stop()
                    d["rec"] = None
                    log_event("record", d["id"], "auto stop (" + ("offline" if stale else "quiet") + ")")


# --------------------------------------------------------------------------
# Frame ingest — shared by phone uploads (/frame) and RTSP camera workers
# --------------------------------------------------------------------------
def ingest_frame(did, jpeg, w=0, h=0, motion=0.0, net="", ip="", kind="phone", vendor=""):
    now = time.time()
    with LOCK:
        d = DEVICES.get(did)
        if d is None:
            d = new_device(did, kind)
            DEVICES[did] = d
        if kind and d.get("kind") != kind:
            d["kind"] = kind
        if net and net != d.get("net"):
            if d.get("net"):
                log_event("net", did, net)
            d["net"] = net
        if ip:
            d["ip"] = ip
        if vendor:
            d["vendor"] = vendor
        d["jpeg"] = jpeg
        d["seq"] += 1
        d["frames"] += 1
        d["last"] = now
        if w and h:
            d["w"], d["h"] = w, h
        d["recent"].append(now)
        d["recent"] = [t for t in d["recent"] if now - t <= 3.0]
        if len(d["recent"]) >= 2 and d["recent"][-1] > d["recent"][0]:
            d["fps"] = round((len(d["recent"]) - 1) / (d["recent"][-1] - d["recent"][0]), 1)

        d["motion"] = motion
        if motion >= MOTION_THRESH:
            if now - d["motion_ts"] > 1.0:
                d["motion_events"] += 1
                log_event("motion", did, f"score {motion:.3f}")
                if CONFIG["snap_on_motion"] and (now - d["last_snap"]) >= SNAP_COOLDOWN_SEC:
                    name = save_motion_snapshot(did, jpeg)
                    if name:
                        d["last_snap"] = now
                        d["snapshots"] += 1
                        log_event("snapshot", did, name)
            d["motion_ts"] = now
            d["last_motion"] = now

        rec = d["rec"]
        if rec is None and d["auto_record"] and motion >= MOTION_THRESH:
            rec = Recorder(did, d["w"], d["h"], d["fps"], "motion")
            d["rec"] = rec
            log_event("record", did, "auto start")
        if rec is not None:
            rec.feed(jpeg, d["seq"])


def jpeg_size(buf):
    """(width, height) from a JPEG's SOF marker — cheap, no decoding."""
    i, n = 2, len(buf)
    while i + 9 < n:
        if buf[i] != 0xFF:
            i += 1
            continue
        m = buf[i + 1]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = (buf[i + 5] << 8) | buf[i + 6]
            w = (buf[i + 7] << 8) | buf[i + 8]
            return w, h
        if m == 0xD8 or m == 0xD9 or 0xD0 <= m <= 0xD7 or m == 0x01:
            i += 2
            continue
        seg = (buf[i + 2] << 8) | buf[i + 3]
        if seg < 2:
            i += 2
            continue
        i += 2 + seg
    return 0, 0


# --------------------------------------------------------------------------
# Login guard — a wrong password must never turn into an account lockout.
#
# Dahua / Hikvision lock the account (and blacklist the Mac's IP) after ~5
# failed logins. The old worker walked its 10 candidate URLs in 10 seconds,
# i.e. 10 failed logins per camera per round — that is what turned a simple
# 401 (wrong password) into a 403 (access denied) after a few seconds.
# Now: one attempt per credential, stop on 401/403, then cool down.
# --------------------------------------------------------------------------
AUTH_FAILS = {}            # did -> [timestamps of 401/403]
AUTH_LOCK = {}             # did -> {"until": ts, "code": "401"|"403"}
AUTH_WINDOW = 600.0        # failures older than this are forgotten
AUTH_MAX_TRIES = 3         # wrong tries allowed inside AUTH_WINDOW
AUTH_WAIT_401 = 60.0       # cool-down after "wrong password"
AUTH_WAIT_403 = 300.0      # cool-down after "access denied / locked"

AUTH_TEXT = {
    "401": "password မှားနေတယ် (user/pass စစ်ပါ)",
    "403": "camera က account lock လုပ်ထားတယ်",
    "404": "stream path မမှန်ပါ",
    "net": "camera နဲ့ မချိတ်နိုင်ပါ — WiFi / IP စစ်ပါ",
    "empty": "stream မရပါ — path / user / password စစ်ပါ",
}


def auth_kind(text):
    """Classify ffmpeg's stderr into 401 / 403 / 404 / net / ''."""
    t = (text or "").lower()
    if re.search(r"\b401\b|unauthori[sz]ed|authorization failed|auth(entication)? failed", t):
        return "401"
    if re.search(r"\b403\b|forbidden|access denied|permission denied", t):
        return "403"
    if re.search(r"\b404\b|not found|stream not found|no such", t):
        return "404"
    if re.search(r"refused|unreachable|no route|timed out|timeout|network is down|"
                 r"failed to resolve", t):
        return "net"
    return ""


def auth_left(did):
    """Seconds the camera is still cooling down (0 = ready to try)."""
    g = AUTH_LOCK.get(did)
    if not g:
        return 0
    left = int(g["until"] - time.time())
    if left <= 0:
        AUTH_LOCK.pop(did, None)
        return 0
    return left


def auth_note_fail(did, code):
    """Record one failed login and start the cool-down."""
    now = time.time()
    lst = [t for t in AUTH_FAILS.get(did, []) if now - t < AUTH_WINDOW]
    lst.append(now)
    AUTH_FAILS[did] = lst
    wait = AUTH_WAIT_403 if code == "403" else AUTH_WAIT_401
    if len(lst) >= AUTH_MAX_TRIES:
        wait = max(wait, AUTH_WAIT_403)      # too many tries — force a real pause
    AUTH_LOCK[did] = {"until": now + wait, "code": code}
    return wait


def auth_gate(did, fresh_creds=False):
    """May we try to log in right now? -> (ok, seconds_left)

    fresh_creds=True means the user just typed a user/password: that earns one
    more try, unless the camera already got AUTH_MAX_TRIES wrong ones.
    """
    now = time.time()
    lst = [t for t in AUTH_FAILS.get(did, []) if now - t < AUTH_WINDOW]
    AUTH_FAILS[did] = lst
    left = auth_left(did)
    if fresh_creds:
        if len(lst) >= AUTH_MAX_TRIES:
            return False, left or int(AUTH_WAIT_401)
        return True, 0
    if left:
        return False, left
    return True, 0


def auth_reset(did):
    AUTH_FAILS.pop(did, None)
    AUTH_LOCK.pop(did, None)


# --------------------------------------------------------------------------
# RTSP camera worker — ffmpeg pulls the stream, we keep JPEG frames in RAM
# --------------------------------------------------------------------------
class RtspCam:
    """One thread per camera: ffmpeg (RTSP -> MJPEG on stdout, 64x48 gray on fd 3).

    The gray pipe is used for motion detection (mean abs frame diff), the same
    score the phone page computes in the browser. Nothing is written to disk
    unless the viewer presses Record / enables Auto.
    """

    def __init__(self, did, urls, ip="", vendor=""):
        self.did = did
        self.urls = [u for u in urls if u]
        self.idx = 0
        self.ip = ip
        self.vendor = vendor
        self.stop_evt = threading.Event()
        self.proc = None
        self.th = None
        self.err = ""
        self.frames_ok = 0
        self.last_motion = 0.0
        self.working_url = ""
        self.auth_code = ""        # "401" / "403" — last login error, if any

    # -- lifecycle --------------------------------------------------------
    def start(self):
        if self.th is None or not self.th.is_alive():
            self.th = threading.Thread(target=self._run, daemon=True)
            self.th.start()

    def stop(self):
        self.stop_evt.set()
        p = self.proc
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    def alive(self):
        return self.th is not None and self.th.is_alive()

    # -- supervisor -------------------------------------------------------
    def _run(self):
        backoff = 1.0
        while not self.stop_evt.is_set():
            if not self.urls:
                self.err = "URL မရှိပါ"
                return
            url = self.urls[self.idx % len(self.urls)]
            self.auth_code = ""
            ok = self._once(url)
            if self.stop_evt.is_set():
                break
            if ok:
                backoff = 1.0
                self.working_url = url
                if self.frames_ok:
                    auth_reset(self.did)      # the password is right after all
            elif self.auth_code in ("401", "403"):
                # One wrong password is enough information: stop here instead of
                # walking every candidate URL, which would lock the account.
                auth_note_fail(self.did, self.auth_code)
                self.err = AUTH_TEXT[self.auth_code] + " · " + self.auth_code
                return
            else:
                time.sleep(backoff)
                backoff = min(10.0, backoff * 1.7)
                if len(self.urls) > 1 and self.frames_ok == 0:
                    # this path never produced a frame — try the next one
                    self.idx += 1
                    backoff = 1.0

    def _once(self, url):
        if not FFMPEG:
            self.err = "ffmpeg မရှိပါ — Mac မှာ `brew install ffmpeg` လုပ်ပါ"
            return False
        try:
            r_gray, w_gray = os.pipe()
        except OSError as e:
            self.err = str(e)
            return False
        cmd = [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin",
        ]
        if url.lower().startswith("rtsp"):
            cmd += ["-rtsp_transport", "tcp"]
        cmd += [
            "-probesize", "500000", "-analyzeduration", "1000000",
            "-rw_timeout", "6000000",
            "-i", url,
            "-filter_complex",
            "[0:v]fps=%d,split=2[a][b];[a]scale=-2:%d[j];[b]scale=64:48,format=gray[m]"
            % (CCTV_FPS, CCTV_HEIGHT),
            "-map", "[j]", "-c:v", "mjpeg", "-q:v", "5", "-f", "mjpeg", "pipe:1",
            "-map", "[m]", "-f", "rawvideo", "pipe:%d" % w_gray,
        ]

        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 stdin=subprocess.DEVNULL, pass_fds=(w_gray,),
                                 bufsize=0)
        except Exception as e:
            self.err = str(e)
            try:
                os.close(r_gray)
                os.close(w_gray)
            except OSError:
                pass
            return False
        os.close(w_gray)
        self.proc = p
        self.err = ""
        got = [0]

        def _gray():
            n = 64 * 48
            prev, buf = None, b""
            while not self.stop_evt.is_set():
                try:
                    chunk = os.read(r_gray, 16384)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while len(buf) >= n:
                    frame, buf = buf[:n], buf[n:]
                    if prev is not None:
                        diff = sum(abs(a - b) for a, b in zip(frame, prev)) / (n * 255.0)
                        self.last_motion = min(1.0, diff)
                    prev = frame
            try:
                os.close(r_gray)
            except OSError:
                pass

        def _stderr():
            tail = []
            for line in iter(p.stderr.readline, b""):
                s = line.decode("utf-8", "replace").strip()
                if s:
                    tail.append(s)
                    tail = tail[-3:]
                    self.err = " | ".join(tail)

        tg = threading.Thread(target=_gray, daemon=True)
        te = threading.Thread(target=_stderr, daemon=True)
        tg.start()
        te.start()

        buf = b""
        try:
            while not self.stop_evt.is_set():
                chunk = p.stdout.read(65536)
                if not chunk:
                    break
                buf += chunk
                while True:
                    s = buf.find(b"\xff\xd8")
                    if s < 0:
                        buf = buf[-2:]
                        break
                    e = buf.find(b"\xff\xd9", s + 2)
                    if e < 0:
                        if s:
                            buf = buf[s:]
                        break
                    jpg = buf[s:e + 2]
                    buf = buf[e + 2:]
                    w, h = jpeg_size(jpg)
                    got[0] += 1
                    self.frames_ok += 1
                    ingest_frame(self.did, jpg, w, h, self.last_motion,
                                 net=CCTV_NET, kind="cctv", vendor=self.vendor)
        except Exception as e:
            self.err = str(e)
        finally:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            self.proc = None
            try:
                p.stdout.close()
                p.stderr.close()
            except Exception:
                pass
            try:
                te.join(timeout=1.5)
            except Exception:
                pass
        if got[0] == 0:
            code = auth_kind(self.err)
            self.auth_code = code
            if code:
                self.err = AUTH_TEXT.get(code, self.err) + " · " + code
            elif not self.err:
                self.err = AUTH_TEXT["empty"]
        return got[0] > 0


# --------------------------------------------------------------------------
# CCTV registry (persisted in cctv.json)
# --------------------------------------------------------------------------
def cctv_id(ip):
    return "cctv-" + re.sub(r"[^0-9A-Za-z]+", "-", ip).strip("-")


def mask_url(u):
    return re.sub(r"(rtsp://[^:/@]+):[^@]*@", r"\1:***@", u or "")


def rtsp_candidates(ip, user="", pwd="", vendor="", quality="main"):
    """Try the paths real cameras use, most likely first.

    quality="main" -> 1080p/4MP stream, quality="sub" -> the low-res sub stream
    (much lighter: 4 cameras in the wall on a laptop is fine on sub).
    """
    cred = ""
    if user:
        cred = "%s:%s@" % (quote(user, safe=""), quote(pwd or "", safe=""))
    base = "rtsp://%s%s:554" % (cred, ip)
    xm = "/user=%s&password=%s&channel=1&stream=%d.sdp?" % (
        quote(user or "admin", safe=""), quote(pwd or "", safe=""),
        0 if quality != "sub" else 1)                     # XMEye
    if quality == "sub":
        common = ["/Streaming/Channels/102",              # Hikvision sub
                  "/cam/realmonitor?channel=1&subtype=1",  # Dahua sub
                  xm,
                  "/live/ch1", "/stream2", "/1/2", "/h264_1", "/video2", "/"]
    else:
        common = ["/Streaming/Channels/101",              # Hikvision main
                  "/cam/realmonitor?channel=1&subtype=0",  # Dahua main
                  xm,
                  "/live/ch0", "/stream1", "/h264", "/1/1", "/live.sdp", "/video1", "/"]
    v = (vendor or "").lower()
    if "dahua" in v:
        order = [common[1]] + [c for c in common if c != common[1]]
    elif "xmeye" in v or "general" in v:
        order = [common[2]] + [c for c in common if c != common[2]]
    else:
        order = common
    return [base + c for c in order]


def save_cctv():
    try:
        data = [{"ip": c["ip"], "name": c["name"], "room": c.get("room", ""),
                 "vendor": c["vendor"], "url": c["url"], "user": c.get("user", ""),
                 "quality": c.get("quality", "main")}
                for c in CCTV.values()]
        tmp = CCTV_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, CCTV_FILE)
    except OSError:
        pass


def load_cctv(start=True):
    try:
        with open(CCTV_FILE, encoding="utf-8") as f:
            items = json.load(f)
    except (OSError, ValueError):
        return
    for it in items if isinstance(items, list) else []:
        ip = str(it.get("ip") or "").strip()
        if not ip:
            continue
        urls = [it.get("url")] if it.get("url") else rtsp_candidates(
            ip, it.get("user", ""), "", it.get("vendor", ""))
        add_cctv(ip, it.get("name") or ip, it.get("vendor", ""), urls,
                 save=False, start=start, user=it.get("user", ""), url=it.get("url") or "",
                 room=it.get("room", ""), quality=it.get("quality") or "main")


def add_cctv(ip, name="", vendor="", urls=None, save=True, start=True,
             user="", url="", room="", quality="main"):
    did = cctv_id(ip)
    urls = [u for u in (urls or []) if u]
    with LOCK:
        old = CAMS.get(did)
        dev = DEVICES.get(did)
        if dev is None:
            dev = new_device(did, "cctv")
            DEVICES[did] = dev
        dev["kind"] = "cctv"
        dev["net"] = CCTV_NET
        dev["ip"] = ip
        dev["vendor"] = vendor
        dev["rtsp"] = mask_url(urls[0] if urls else "")
        dev["last"] = max(dev.get("last", 0.0), time.time())
        cname = name or (vendor + " " + ip).strip()
        dev["label"] = cname
        dev["room"] = room or dev.get("room") or ""
        prev = CCTV.get(did) or {}
        CCTV[did] = {"id": did, "ip": ip, "name": cname,
                     "room": room or prev.get("room", ""),
                     "vendor": vendor, "url": url or (urls[0] if urls else ""),
                     "user": user, "urls": urls,
                     "quality": "sub" if quality == "sub" else "main"}
    if old:
        old.stop()
    cam = RtspCam(did, urls, ip=ip, vendor=vendor)
    CAMS[did] = cam
    if start:
        cam.start()
    if save:
        save_cctv()
    log_event("cctv", did, "added " + (vendor or ip))
    return did


def remove_cctv(did):
    cam = CAMS.pop(did, None)
    if cam:
        cam.stop()
    with LOCK:
        CCTV.pop(did, None)
        DEVICES.pop(did, None)
    save_cctv()
    log_event("cctv", did, "removed")


def rename_cctv(did, name=None, room=None):
    """Rename a camera and/or move it to another room. Returns the new record."""
    c = CCTV.get(did)
    if not c:
        return None
    if name is not None:
        c["name"] = (name or "").strip()[:40] or c["ip"]
    if room is not None:
        c["room"] = (room or "").strip()[:24]
    with LOCK:
        dev = DEVICES.get(did)
        if dev is not None:
            dev["label"] = c["name"]
            dev["room"] = c.get("room", "")
    save_cctv()
    log_event("cctv", did, "renamed " + c["name"] + (" / " + c["room"] if c.get("room") else ""))
    return c


def url_creds(url):
    """Pull user/pass out of rtsp://user:pass@host/... so we can rebuild URLs."""
    m = re.match(r"^rtsps?://([^:/@]+):([^@]*)@", url or "")
    if m:
        return unquote(m.group(1)), unquote(m.group(2))
    m = re.match(r"^rtsps?://([^:@/]+)@", url or "")
    return (unquote(m.group(1)), "") if m else ("", "")


def set_quality(did, quality):
    """Switch one camera between main (HD) and sub (SD) stream and reconnect."""
    c = CCTV.get(did)
    if not c:
        return None
    q = "sub" if quality == "sub" else "main"
    user, pwd = url_creds(c.get("url", ""))
    user = user or c.get("user", "")
    urls = rtsp_candidates(c["ip"], user, pwd, c.get("vendor", ""), quality=q)
    add_cctv(c["ip"], c["name"], c.get("vendor", ""), urls, save=True,
             user=user, url="", room=c.get("room", ""), quality=q)
    return cctv_list_one(did)


def restart_cctv(did):
    """Reconnect a camera (after it rebooted / changed IP / wifi dropped)."""
    c = CCTV.get(did)
    cam = CAMS.get(did)
    if not c or not cam:
        return None
    urls = c.get("urls") or [c.get("url")]
    cam.stop()
    fresh = RtspCam(did, urls, ip=c["ip"], vendor=c.get("vendor", ""))
    with LOCK:
        CAMS[did] = fresh
        dev = DEVICES.get(did)
        if dev is not None:
            dev["last"] = time.time()
    fresh.start()
    log_event("cctv", did, "reconnect")
    return cctv_list_one(did)


def cctv_list_one(did):
    for row in cctv_list():
        if row["id"] == did:
            return row
    return None


def cctv_list():
    out = []
    now = time.time()
    for did, c in list(CCTV.items()):
        cam = CAMS.get(did)
        d = DEVICES.get(did) or {}
        err = cam.err if cam else ""
        left = auth_left(did)
        running = bool(cam and cam.alive())
        if left and not running:
            code = (AUTH_LOCK.get(did) or {}).get("code", "401")
            err = "%s — %d စက္ကန့်စောင့်ပါ" % (AUTH_TEXT.get(code, code), left)
        elif not running and cam is not None and cam.auth_code:
            err = "⟳ နှိပ်ပြီး password မှန်အောင် ပြန်ထည့်ပါ — " + AUTH_TEXT.get(cam.auth_code, "")
        out.append({
            "id": did, "ip": c["ip"], "name": c["name"], "vendor": c["vendor"],
            "room": c.get("room", ""),
            "quality": c.get("quality", "main"),
            "url": mask_url(c["url"]), "user": c.get("user", ""),
            "online": ((now - d.get("last", 0)) < DEVICE_STALE_SEC and bool(cam and cam.frames_ok)),
            "frames": cam.frames_ok if cam else 0,
            "error": err,
            "auth": (cam.auth_code if cam else "") or "",
            "wait": left,
            "working": bool(cam and cam.working_url),
        })
    return out


# --------------------------------------------------------------------------
# LAN scan (WiFi -> devices -> cameras), runs in a background thread
# --------------------------------------------------------------------------
def is_private_ip(ip):
    """RFC1918 / link-local / CGNAT (Tailscale 100.x) — the only ranges we sweep."""
    try:
        a, b = [int(x) for x in ip.split(".")[:2]]
    except ValueError:
        return False
    return (a == 10 or a == 127 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31)
            or (a == 169 and b == 254) or (a == 100 and 64 <= b <= 127))


def start_scan():
    if SCAN["running"]:
        return False
    SCAN.update({"running": True, "stage": "စတင်နေသည်…", "progress": 0,
                 "found": [], "error": "", "at": 0.0, "subnet": "", "count": 0,
                 "diag": {}, "hint": ""})
    threading.Thread(target=_scan_thread, daemon=True).start()
    return True


def _scan_thread():
    try:
        if lan_scan is None:
            raise RuntimeError("lan_scan.py မတွေ့ပါ")
        iface = lan_scan.default_iface()
        ip, prefix = lan_scan.iface_ipv4(iface)
        if not ip:
            raise RuntimeError("WiFi interface/IP မတွေ့ပါ — server က WiFi ချိတ်ထားတဲ့ Mac ပေါ်မှာ run ပါ")
        if not is_private_ip(ip):
            # VPS / cloud server: its interface is a public IP -> never sweep a provider's /24
            raise RuntimeError(
                "server က WiFi/LAN ပေါ်မှာ မရှိပါ (%s = public IP) — public network ကို စကင်မလုပ်ပါ။ "
                "အိမ် WiFi ချိတ်ထားတဲ့ Mac ပေါ်မှာ server ကို run ပါ (သို့) OWN_SUBNET=192.168.1.0/24 ပေးပါ" % ip)
        prefix = 24
        SCAN["subnet"] = "%s/%d" % (ip, prefix)
        prefix3 = ".".join(ip.split(".")[:3]) + "."
        gw = lan_scan.default_gateway()
        diag = {"iface": iface or "", "ip": ip, "gateway": gw,
                "alive": 0, "arp": 0, "udp": 0, "onvif": 0, "tcp": 0}
        SCAN["diag"] = diag
        hosts = lan_scan.subnet_hosts(ip, prefix)

        SCAN["stage"] = "ping sweep — %d host" % len(hosts)
        alive = lan_scan.ping_sweep(hosts)
        diag["alive"] = len(alive)

        arp = {k: v for k, v in lan_scan.read_arp().items() if k.startswith(prefix3)}
        if len(arp) < 2:
            # ICMP may be blocked — or macOS Local Network privacy stopped ping.
            # One UDP datagram per host fills the ARP cache without needing root.
            SCAN["stage"] = "ARP sweep (UDP)"
            try:
                arp2 = lan_scan.udp_arp_sweep(hosts)
                in_sub = {k: v for k, v in arp2.items() if k.startswith(prefix3)}
                diag["udp"] = len(in_sub)
                arp.update(in_sub)
            except Exception:
                pass
        diag["arp"] = len(arp)

        cand = sorted(set(alive) | set(arp.keys()))
        onvif = {}
        try:
            SCAN["stage"] = "ONVIF discovery"
            onvif = lan_scan.onvif_discover(2.0)
        except Exception:
            onvif = {}
        diag["onvif"] = len(onvif)
        cand = sorted(set(cand) | set(onvif.keys()))

        if not cand:
            # Still nothing: plain TCP connect on camera-ish ports (no ICMP / ARP).
            SCAN["stage"] = "TCP probe — port 554/80/8000/34567"
            try:
                hits = lan_scan.tcp_sweep(hosts)
                diag["tcp"] = len(hits)
                cand = sorted(hits.keys())
            except Exception:
                pass

        SCAN["stage"] = "port scan — device %d ခု" % len(cand)
        found = []
        for i, h in enumerate(cand):
            SCAN["progress"] = int(90 * i / max(1, len(cand)))
            r = lan_scan.scan_host(h, lan_scan.DEFAULT_PORTS, 0.35, True)
            r["mac"] = arp.get(h, "")
            r["vendor"] = lan_scan.vendor_of(r["mac"]) if r["mac"] else ""
            r["name"] = lan_scan.reverse_name(h)
            if h in onvif:
                r["notes"].append("ONVIF: " + onvif[h][0])
            rtsp_ok = any(n.startswith("RTSP:") for n in r["notes"])
            kind, extra = lan_scan.classify(r["ports"], r["vendor"], r["server"], r["title"], rtsp_ok)
            r["kind"] = kind
            r["notes"] = extra + r["notes"]
            r["is_cam"] = (kind == "IP camera")
            r["did"] = cctv_id(h) if r["is_cam"] else ""
            r["added"] = r["did"] in CCTV if r["is_cam"] else False
            r["rtsp"] = ("rtsp://%s:554/" % h) if r["is_cam"] else ""
            found.append(r)
        SCAN["found"] = found
        SCAN["count"] = len(found)
        SCAN["progress"] = 100
        SCAN["at"] = time.time()
        SCAN["stage"] = "ပြီးပါပြီ — device %d ခု" % len(found)

        cams = [r for r in found if r["is_cam"]]
        if not found:
            if not diag["alive"] and not diag["arp"] and not diag["tcp"]:
                SCAN["hint"] = (
                    "ဒီ Mac ကနေ WiFi ပေါ်က device တစ်ခုမှ မမြင်ရပါ — Mac ကို Local Network permission "
                    "ပေးပါ (System Settings → Privacy & Security → Local Network → Terminal / python3 ON)၊ "
                    "WiFi ချိတ်ထားလား စစ်ပါ (Mac IP %s · gateway %s)" % (ip, gw or "?"))
            else:
                SCAN["hint"] = (
                    "device %d ခု တွေ့ပေမယ့် camera မပါပါ — camera က တခြား WiFi/subnet (ဥပမာ 192.168.1.x) "
                    "ပေါ်မှာ ဖြစ်နိုင်တယ်။ camera ကို ဒီ WiFi ပေါ် ချိတ်ပါ (သို့) camera IP ကို router "
                    "subnet (%sx) ထဲ ပြောင်းပါ" % (len(found), prefix3))
        elif not cams:
            SCAN["hint"] = (
                "device %d ခု တွေ့ပေမယ့် IP camera မပါပါ — camera က WiFi မချိတ်ရသေးဘူး (သို့) "
                "တခြား subnet ပေါ်မှာ ဖြစ်နိုင်တယ်။ camera ကို ဒီ WiFi ပေါ် ချိတ်ပါ၊ ပြီးရင် ပြန်စကင်ပါ" % len(found))
        else:
            SCAN["hint"] = ""
        log_event("scan", SCAN["subnet"], "%d devices" % len(found))
    except Exception as e:
        SCAN["error"] = str(e)
        SCAN["stage"] = "မအောင်မြင်ပါ"
    finally:
        SCAN["running"] = False


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "OwnCam/3.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        line = fmt % args
        if "/frame" in line or "/status" in line:
            return
        sys.stderr.write("[http] %s %s\n" % (self.address_string(), line))

    # -- low level ---------------------------------------------------------
    def _send(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _cookie(self, name):
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _authorized(self):
        """Viewer access: direct localhost (SSH tunnel) or a valid session cookie."""
        return self._local_only() or check_session(self._cookie(COOKIE_NAME))

    def _client_ip(self):
        """Real client IP (Cloudflare puts the phone's IP in CF-Connecting-IP)."""
        cf = self.headers.get("CF-Connecting-IP")
        if cf:
            return cf.strip()[:45]
        xff = self.headers.get("X-Forwarded-For")
        if xff:
            return xff.split(",")[0].strip()[:45]
        return (self.client_address[0] if self.client_address else "")[:45]

    def _local_only(self):
        if self.client_address[0] not in VIEWER_ALLOWED:
            return False
        # A Cloudflare Tunnel / reverse proxy also connects from 127.0.0.1 — those
        # requests always carry CF headers, so they must NOT count as local.
        for h in ("CF-Connecting-IP", "CF-Ray", "Cdn-Loop"):
            if self.headers.get(h):
                return False
        return True

    def _redirect(self, location, cookie=None):
        self.send_response(302)
        self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _serve_static(self, name, ctype="text/html; charset=utf-8", extra=None):
        path = os.path.join(STATIC_DIR, name)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, "not found", "text/plain")
        self._send(200, data, ctype, extra)

    # -- GET ---------------------------------------------------------------
    def do_GET(self):
        parsed = urlsplit(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)

        if path in ("/", "/phone", "/phone.html"):
            return self._serve_static("phone.html")

        # --- PWA assets (public, no auth) --------------------------------
        if path == "/manifest.json":
            return self._serve_static("manifest.json", "application/manifest+json; charset=utf-8")

        if path == "/sw.js":
            return self._serve_static("sw.js", "text/javascript; charset=utf-8", {
                "Service-Worker-Allowed": "/",
            })

        if path in ("/icon-192.png", "/icon-512.png", "/icon-maskable-512.png",
                    "/apple-touch-icon.png", "/favicon.png", "/favicon.ico"):
            name = "favicon.png" if path == "/favicon.ico" else path.lstrip("/")
            return self._serve_static(name, "image/png")

        if path == "/manifest-phone.json":
            t = (qs.get("t") or [""])[0]
            nm = clean_label((qs.get("name") or ["Camera"])[0]) or "Camera"
            start = "/?t=" + quote(t) + "&name=" + quote(nm)
            return self._json({
                "name": "MHT Camera — " + nm,
                "short_name": nm[:12],
                "id": "/phone",
                "start_url": start,
                "scope": "/",
                "display": "standalone",
                "orientation": "any",
                "background_color": "#0b1020",
                "theme_color": "#0b1020",
                "icons": [
                    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                    {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
                ],
            })

        if path == "/wifi/current":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            return self._json(wifi_current())

        if path == "/wifi/scan":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            return self._json(wifi_scan())

        if path == "/lan/probe":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            ip = (qs.get("ip") or [""])[0].strip()
            v4 = re.fullmatch(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})", ip)
            host = re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9\-]*[A-Za-z0-9])?(\.[A-Za-z0-9\-]+)+", ip)
            if v4:
                if not all(0 <= int(g) <= 255 for g in v4.groups()):
                    return self._json({"ok": False, "error": "bad ip"}, 400)
            elif not host:
                return self._json({"ok": False, "error": "bad ip"}, 400)
            ssid = clean_label((qs.get("ssid") or [""])[0])
            res = lan_probe(ip, ssid)
            with LOCK:
                devs = [sanitize_device(v) for v in DEVICES.values()]
            res["group_devices"] = [
                {"id": d["id"], "online": d["online"], "net": d["net"], "ip": d["ip"]}
                for d in devs if not ssid or (d["net"] or "").lower() == ssid.lower()
            ]
            return self._json(res)

        if path == "/cctv/scan":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            return self._json({"ok": True, "scan": dict(SCAN), "cams": cctv_list(),
                               "ffmpeg": bool(FFMPEG)})

        if path == "/offline":
            return self._serve_static("offline.html")

        if path == "/auth/config":
            return self._json({
                "enabled": bool(FIREBASE),
                "apiKey": (FIREBASE or {}).get("apiKey", ""),
                "authDomain": (FIREBASE or {}).get("authDomain", ""),
                "projectId": (FIREBASE or {}).get("projectId", ""),
                "appId": (FIREBASE or {}).get("appId", ""),
            })

        if path in ("/login", "/login.html"):
            return self._serve_static("login.html")

        if path == "/logout":
            return self._redirect("/login", f"{COOKIE_NAME}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0")

        if path in ("/viewer", "/viewer.html"):
            if not self._authorized():
                return self._redirect("/login")
            return self._serve_static("viewer.html")

        if path == "/status":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            now = time.time()
            with LOCK:
                for did in [k for k, v in DEVICES.items()
                            if v.get("kind") != "cctv" and now - v["last"] > DEVICE_FORGET_SEC]:
                    DEVICES.pop(did, None)
                devices = [sanitize_device(v) for v in DEVICES.values()]
            nets = {}
            for dv in devices:
                key = dv["net"] or dv["ip"] or "unknown"
                n = nets.setdefault(key, {
                    "key": key,
                    "name": dv["net"] or ("WiFi · " + (dv["ip"] or "?")),
                    "devices": 0, "online": 0,
                })
                n["devices"] += 1
                if dv["online"]:
                    n["online"] += 1
            return self._json({
                "networks": sorted(nets.values(), key=lambda n: (-n["online"], n["name"])),
                "devices": devices,
                "recordings": list_recordings(),
                "snapshots": list_snapshots()[:30],
                "events": EVENTS[-40:],
                "config": dict(CONFIG),
                "motion_threshold": MOTION_THRESH,
            })

        if path == "/live":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            return self._stream_mjpeg(clean_id((qs.get("id") or [""])[0]))

        if path == "/snapshot":
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            did = clean_id((qs.get("id") or [""])[0])
            with LOCK:
                d = DEVICES.get(did)
                jpeg = d["jpeg"] if d else None
            if not jpeg:
                return self._send(404, "no frame yet", "text/plain")
            return self._send(200, jpeg, "image/jpeg", {
                "Content-Disposition": f'attachment; filename="{did}-snapshot.jpg"'
            })

        if path.startswith("/recordings/"):
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            name = unquote(path[len("/recordings/"):])
            if not re.fullmatch(r"[\w.\-]+\.avi", name):
                return self._send(400, "bad name", "text/plain")
            fp = os.path.join(RECORD_DIR, name)
            try:
                with open(fp, "rb") as f:
                    data = f.read()
            except OSError:
                return self._send(404, "not found", "text/plain")
            return self._send(200, data, "video/x-msvideo", {
                "Content-Disposition": f'attachment; filename="{name}"'
            })

        if path.startswith("/snapshots/"):
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            name = unquote(path[len("/snapshots/"):])
            if not re.fullmatch(r"[\w.\-]+\.jpg", name):
                return self._send(400, "bad name", "text/plain")
            fp = os.path.join(SNAP_DIR, name)
            try:
                with open(fp, "rb") as f:
                    data = f.read()
            except OSError:
                return self._send(404, "not found", "text/plain")
            return self._send(200, data, "image/jpeg", {
                "Content-Disposition": f'attachment; filename="{name}"'
            })

        return self._send(404, "not found", "text/plain")

    # -- POST --------------------------------------------------------------
    def do_POST(self):
        parsed = urlsplit(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)

        if path == "/login":
            return self._handle_login()

        if path == "/auth/firebase":
            return self._handle_firebase_login()

        if path == "/frame":
            return self._handle_frame(qs)

        if path in ("/record", "/autorecord", "/config"):
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            return self._handle_control(path, qs)

        if path in ("/cctv/scan", "/cctv/add", "/cctv/remove", "/cctv/test", "/cctv/rename",
                    "/cctv/quality", "/cctv/restart", "/cctv/creds"):
            if not self._authorized():
                return self._send(403, "forbidden", "text/plain")
            return self._handle_cctv(path, qs)

        return self._send(404, "not found", "text/plain")

    def _drain(self, length):
        """Consume an unread request body so the socket does not reset on close.

        Without this, rejecting a request early leaves the body in the socket and
        the peer (or a reverse proxy in front of us) sees a broken response.
        """
        left = min(max(int(length or 0), 0), MAX_FRAME_BYTES)
        while left > 0:
            chunk = self.rfile.read(min(65536, left))
            if not chunk:
                break
            left -= len(chunk)

    def _login_error(self, msg, code):
        html = (
            '<!DOCTYPE html><html lang="my"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Login — OwnCam</title><style>'
            'body{margin:0;background:#080b14;color:#e8eefc;font:16px/1.6 -apple-system,BlinkMacSystemFont,'
            '"Segoe UI",Roboto,"Noto Sans","Padauk",sans-serif;display:flex;align-items:center;'
            'justify-content:center;min-height:100vh;padding:24px}'
            '.box{background:#111827;border:1px solid #1e293b;border-radius:16px;padding:28px;max-width:380px;width:100%}'
            '.err{color:#ffb3b3;background:#3a1717;border:1px solid #6b2b2b;border-radius:10px;padding:12px 14px;font-size:14px}'
            'a{display:inline-block;margin-top:18px;color:#7fb0ff;text-decoration:none;font-weight:600}'
            '</style></head><body><div class="box">'
            f'<div class="err">{msg}</div><a href="/login">← ပြန်စမ်းမယ်</a>'
            '</div></body></html>'
        )
        return self._send(code, html, "text/html; charset=utf-8")

    def _handle_login(self):
        ip = self.client_address[0]
        cnt, until = LOGIN_FAILS.get(ip, [0, 0.0])
        if until > time.time():
            return self._login_error("အကြိမ်များစွာ မှားထားတယ် — တစ်မိနစ်နေပြီး ပြန်စမ်းပါ", 429)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        body = self.rfile.read(min(max(length, 0), 4096)).decode("utf-8", "replace")
        form = parse_qs(body)
        given = (form.get("password") or [""])[0]
        if not ADMIN_PASS or not hmac.compare_digest(given, ADMIN_PASS):
            cnt += 1
            if cnt >= 8:
                LOGIN_FAILS[ip] = [0, time.time() + 60]
            else:
                LOGIN_FAILS[ip] = [cnt, 0.0]
            return self._login_error("Password မှားနေတယ်", 401)
        LOGIN_FAILS.pop(ip, None)
        cookie = (f"{COOKIE_NAME}={make_session()}; Path=/; HttpOnly; Secure; "
                  f"SameSite=Lax; Max-Age={SESSION_TTL}")
        return self._redirect("/viewer", cookie)

    def _handle_firebase_login(self):
        if not FIREBASE:
            return self._json({"ok": False, "error": "firebase not configured"}, 400)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(min(max(length, 0), 16384)).decode("utf-8", "replace")
        try:
            id_token = (json.loads(raw or "{}").get("idToken") or "").strip()
        except ValueError:
            id_token = ""
        email, err = verify_firebase_token(id_token)
        if err:
            return self._json({"ok": False, "error": err}, 401)
        if email not in ADMINS:
            log_event("auth", email, "denied (not admin)")
            return self._json({"ok": False, "error": "not_allowed"}, 403)
        log_event("auth", email, "google sign-in")
        cookie = (f"{COOKIE_NAME}={make_session()}; Path=/; HttpOnly; Secure; "
                  f"SameSite=Lax; Max-Age={SESSION_TTL}")
        body = json.dumps({"ok": True, "email": email}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", cookie)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _handle_frame(self, qs):
        token = (qs.get("t") or [""])[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._send(400, "bad length", "text/plain")
        if not TOKEN or not hmac.compare_digest(token, TOKEN):
            self._drain(length)
            return self._send(403, "bad token", "text/plain")
        if length <= 0 or length > MAX_FRAME_BYTES:
            self._drain(length)
            return self._send(413, "frame too large", "text/plain")
        body = self.rfile.read(length)
        if not body.startswith(b"\xff\xd8"):
            return self._send(400, "body must be JPEG", "text/plain")

        did = clean_id((qs.get("id") or ["phone"])[0])
        try:
            w = int((qs.get("w") or ["0"])[0])
            h = int((qs.get("h") or ["0"])[0])
        except ValueError:
            w = h = 0
        motion = to_float((qs.get("motion") or ["0"])[0])
        net = clean_label((qs.get("net") or [""])[0])
        ip = self._client_ip()
        ingest_frame(did, body, w, h, motion, net, ip, "phone")
        return self._send(200, '{"ok":true}', "application/json")

    def _handle_control(self, path, qs):
        if path == "/config":
            return self._handle_config(qs)
        did = clean_id((qs.get("id") or [""])[0])
        with LOCK:
            d = DEVICES.get(did)
            if d is None:
                return self._json({"ok": False, "error": "unknown device"}, 404)
            if path == "/record":
                action = (qs.get("action") or [""])[0]
                if action == "start":
                    if d["rec"] is None:
                        d["rec"] = Recorder(did, d["w"], d["h"], d["fps"], "manual")
                        log_event("record", did, "manual start")
                    return self._json({"ok": True, "recording": d["rec"].info()})
                if action == "stop":
                    if d["rec"] is not None:
                        d["last_recording"] = d["rec"].stop()
                        d["rec"] = None
                        log_event("record", did, "manual stop")
                    return self._json({"ok": True, "last_recording": d["last_recording"]})
                return self._json({"ok": False, "error": "action must be start|stop"}, 400)
            # /autorecord
            enabled = (qs.get("enabled") or ["0"])[0] in ("1", "true", "yes")
            d["auto_record"] = enabled
            log_event("auto", did, "on" if enabled else "off")
            if not enabled and d["rec"] is not None and d["rec"].tag == "motion":
                d["last_recording"] = d["rec"].stop()
                d["rec"] = None
            return self._json({"ok": True, "auto_record": d["auto_record"]})

    def _handle_config(self, qs):
        global MOTION_THRESH
        if "motion" in qs:
            MOTION_THRESH = max(0.002, min(0.5, to_float(qs["motion"][0], MOTION_THRESH, 0.002, 0.5)))
        if "snap" in qs:
            CONFIG["snap_on_motion"] = qs["snap"][0] in ("1", "true", "yes", "on")
        return self._json({
            "ok": True,
            "motion_threshold": round(MOTION_THRESH, 4),
            "config": dict(CONFIG),
        })

    # -- CCTV (RTSP) control ----------------------------------------------
    def _handle_cctv(self, path, qs):
        def q(name, default=""):
            return (qs.get(name) or [default])[0].strip()

        if path == "/cctv/scan":
            started = start_scan()
            return self._json({"ok": True, "started": started, "scan": dict(SCAN)})

        if path == "/cctv/add":
            ip = q("ip")
            if not re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", ip) or not all(0 <= int(x) <= 255 for x in ip.split(".")):
                return self._json({"ok": False, "error": "IP မမှန်ပါ"}, 400)
            user, pwd = q("user"), q("pass")
            url, sub = q("url"), q("path")
            vendor, name, room = q("vendor"), q("name"), q("room")
            quality = "sub" if q("quality") == "sub" else "main"
            ok, left = auth_gate(cctv_id(ip), fresh_creds=True)
            if not ok:
                return self._json({"ok": False, "wait": left,
                                   "error": "စမ်းပြီး %d ကြိမ်မှားနေပြီ — %d စက္ကန့်စောင့်ပြီးမှ ပြန်စမ်းပါ "
                                            "(မဟုတ်ရင် camera က account ကို lock လုပ်လိမ့်မယ်)" % (AUTH_MAX_TRIES, left)}, 429)
            if url:
                if not re.match(r"^(rtsps?|https?)://", url, re.I):
                    return self._json({"ok": False, "error": "rtsp:// နဲ့ စရမယ်"}, 400)
                urls = [url]
            elif sub:
                cred = ("%s:%s@" % (quote(user, safe=""), quote(pwd, safe=""))) if user else ""
                urls = ["rtsp://%s%s:554%s" % (cred, ip, sub if sub.startswith("/") else "/" + sub)]
            else:
                urls = rtsp_candidates(ip, user, pwd, vendor, quality=quality)
            did = add_cctv(ip, name or (vendor + " " + ip).strip(), vendor, urls,
                           user=user, url=url or urls[0], room=room, quality=quality)
            return self._json({"ok": True, "id": did, "trying": len(urls),
                               "url": mask_url(url or urls[0])})

        if path == "/cctv/creds":
            # user typed a new user/password for a camera that is already added
            did = q("id")
            c = CCTV.get(did)
            if not c:
                ip = q("ip")
                c = CCTV.get(cctv_id(ip)) if ip else None
                did = cctv_id(ip) if (ip and c) else did
            if not c:
                return self._json({"ok": False, "error": "မတွေ့ပါ"}, 404)
            user, pwd = q("user"), q("pass")
            ok, left = auth_gate(did, fresh_creds=True)
            if not ok:
                return self._json({"ok": False, "wait": left,
                                   "error": "စမ်းပြီး %d ကြိမ်မှားနေပြီ — %d စက္ကန့်စောင့်ပြီးမှ ပြန်စမ်းပါ" % (AUTH_MAX_TRIES, left)}, 429)
            quality = c.get("quality", "main")
            urls = rtsp_candidates(c["ip"], user, pwd, c.get("vendor", ""), quality=quality)
            add_cctv(c["ip"], c["name"], c.get("vendor", ""), urls, save=True,
                     user=user, url="", room=c.get("room", ""), quality=quality)
            return self._json({"ok": True, "id": did, "trying": len(urls),
                               "url": mask_url(urls[0])})

        if path == "/cctv/rename":
            did = q("id")
            if did not in CCTV:
                ip = q("ip")
                did = cctv_id(ip) if ip else ""
            if did not in CCTV:
                return self._json({"ok": False, "error": "မတွေ့ပါ"}, 404)
            name = q("name") if "name" in qs else None
            room = q("room") if "room" in qs else None
            c = rename_cctv(did, name, room)
            return self._json({"ok": True, "id": did, "name": c["name"],
                               "room": c.get("room", "")})

        if path == "/cctv/quality":
            did = q("id")
            if did not in CCTV:
                return self._json({"ok": False, "error": "မတွေ့ပါ"}, 404)
            ok, left = auth_gate(did, fresh_creds=False)
            if not ok:
                return self._json({"ok": False, "wait": left,
                                   "error": "စောင့်နေဆဲ — %d စက္ကန့်အကြာမှ ပြန်စမ်းပါ" % left}, 429)
            row = set_quality(did, q("q"))
            return self._json({"ok": bool(row), "cam": row})

        if path == "/cctv/restart":
            did = q("id")
            if did not in CCTV:
                return self._json({"ok": False, "error": "မတွေ့ပါ"}, 404)
            ok, left = auth_gate(did, fresh_creds=False)
            if not ok:
                return self._json({"ok": False, "wait": left,
                                   "error": "စောင့်နေဆဲ — %d စက္ကန့်အကြာမှ ပြန်စမ်းပါ" % left}, 429)
            row = restart_cctv(did)
            return self._json({"ok": bool(row), "cam": row})

        if path == "/cctv/remove":
            did = q("id")
            if not did:
                ip = q("ip")
                did = cctv_id(ip) if ip else ""
            if did not in CCTV:
                return self._json({"ok": False, "error": "မတွေ့ပါ"}, 404)
            remove_cctv(did)
            return self._json({"ok": True})

        if path == "/cctv/test":
            url = q("url")
            if not re.match(r"^(rtsps?|https?)://", url, re.I):
                return self._json({"ok": False, "error": "rtsp:// နဲ့ စရမယ်"}, 400)
            if not FFMPEG:
                return self._json({"ok": False, "error": "ffmpeg မရှိပါ"}, 400)
            cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin"]
            if url.lower().startswith("rtsp"):
                cmd += ["-rtsp_transport", "tcp"]
            cmd += ["-rw_timeout", "6000000", "-probesize", "500000",
                    "-analyzeduration", "1000000",
                    "-i", url, "-frames:v", "1", "-f", "null", "-"]
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                err = (p.stderr or "").strip().splitlines()[-2:]
                return self._json({"ok": p.returncode == 0, "error": " | ".join(err)})
            except subprocess.TimeoutExpired:
                return self._json({"ok": False, "error": "timeout (15s)"})
            except Exception as e:
                return self._json({"ok": False, "error": str(e)})

        return self._json({"ok": False, "error": "unknown"}, 404)

    # -- MJPEG stream for the viewer --------------------------------------
    def _stream_mjpeg(self, did):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Accel-Buffering", "no")   # nginx: do not buffer the MJPEG stream
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        last_seq = -1
        started = time.time()
        last_write = started
        try:
            while True:
                with LOCK:
                    d = DEVICES.get(did)
                    if d:
                        jpeg, seq, last = d["jpeg"], d["seq"], d["last"]
                    else:
                        jpeg, seq, last = None, -1, 0
                # ပုံအသစ် မရှိရင် ၅ စက္ကန့်တစ်ခါ နောက်ဆုံးပုံကို ပြန်ပို့ — proxy idle timeout မဖြစ်အောင်
                if jpeg and (seq != last_seq or time.time() - last_write > 5):
                    part = (
                        b"--frame\r\nContent-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                        + jpeg + b"\r\n"
                    )
                    self.wfile.write(part)
                    self.wfile.flush()
                    last_seq = seq
                    last_write = time.time()
                    started = last_write
                else:
                    if time.time() - last > DEVICE_FORGET_SEC:
                        break
                    if not d and time.time() - started > 20:
                        break
                    time.sleep(0.04)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main():
    global TOKEN, MOTION_THRESH, ADMIN_PASS, SESSION_KEY, FIREBASE, ADMINS
    ap = argparse.ArgumentParser(description="OwnCam — view your own phones' cameras on your own WiFi")
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--token", default=None, help="Shared token for phone uploads (default: random)")
    ap.add_argument("--admin-pass", default=None,
                    help="Password for the web viewer/login (default: generated, saved in certs/admin.pass)")
    ap.add_argument("--public-ip", default=None,
                    help="Public IP or hostname to advertise (VPS / NAT). Cert SAN includes it.")
    ap.add_argument("--bind", default="0.0.0.0", help="Listen address (default 0.0.0.0)")
    ap.add_argument("--public-port", type=int, default=None,
                    help="Port shown in the phone URL (default: --port). Use 443 behind a tunnel.")
    ap.add_argument("--motion-threshold", type=float, default=MOTION_THRESH,
                    help="Motion score (0..1) above which a frame counts as motion")
    ap.add_argument("--no-cctv", action="store_true",
                    help="Do not auto-start saved RTSP cameras on boot")
    args = ap.parse_args()

    MOTION_THRESH = max(0.001, min(0.5, args.motion_threshold))
    SESSION_KEY = load_session_key()
    FIREBASE, ADMINS = load_firebase_config()
    if args.admin_pass:
        ADMIN_PASS = args.admin_pass
    else:
        pass_file = os.path.join(CERT_DIR, "admin.pass")
        try:
            ADMIN_PASS = open(pass_file, encoding="utf-8").read().strip()
        except OSError:
            ADMIN_PASS = ""
        if len(ADMIN_PASS) < 6:
            ADMIN_PASS = secrets.token_urlsafe(9).replace("-", "k").replace("_", "m")
            try:
                os.makedirs(CERT_DIR, exist_ok=True)
                with open(pass_file, "w", encoding="utf-8") as f:
                    f.write(ADMIN_PASS)
                os.chmod(pass_file, 0o600)
            except OSError:
                pass
    TOKEN = args.token or secrets.token_urlsafe(5).replace("-", "x").replace("_", "y")
    local_ip = get_local_ip()
    public = (args.public_ip or local_ip).strip()
    san_hosts = [local_ip, "127.0.0.1"]
    if public not in san_hosts:
        san_hosts.append(public)

    try:
        cert, key = ensure_cert(san_hosts)
    except RuntimeError as e:
        print(f"[!] {e}")
        sys.exit(1)

    os.makedirs(RECORD_DIR, exist_ok=True)
    httpd = Server((args.bind, args.port), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=cert, keyfile=key)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=janitor, daemon=True).start()
    if not args.no_cctv:
        load_cctv(start=True)

    pub_port = args.public_port or args.port
    port_part = "" if pub_port == 443 else f":{pub_port}"
    phone_url = f"https://{public}{port_part}/?t={TOKEN}"
    viewer_url = f"https://127.0.0.1:{args.port}/viewer"

    print("=" * 68)
    print("  OwnCam v3 — your own phones' cameras, on your own WiFi")
    print("=" * 68)
    print(f"  PC IP        : {local_ip}")
    if public != local_ip:
        print(f"  Public addr  : {public}")
    print(f"  Phone URL    : {phone_url}")
    print(f"  Viewer (PC)  : {viewer_url}")
    print(f"  Viewer (web) : https://{public}{port_part}/login")
    print(f"  Token        : {TOKEN}")
    print(f"  Admin pass   : {ADMIN_PASS}")
    print(f"  Google login : {'ON (' + ', '.join(sorted(ADMINS)) + ')' if FIREBASE else 'off (no firebase.json)'}")
    print(f"  Recordings   : {RECORD_DIR}")
    print(f"  Snapshots    : {SNAP_DIR}")
    print(f"  Motion thresh: {MOTION_THRESH}")
    print(f"  CCTV / RTSP  : {len(CCTV)} saved · ffmpeg {'✓ ' + FFMPEG if FFMPEG else '✗ (brew install ffmpeg)'}")
    print("-" * 68)
    print("  CCTV ကြည့်ရန် : viewer ထဲက “WiFi စကင်မယ်” → camera ရွေး → user/pass ထည့်")
    print("  ဖုန်း (မလိုအပ်): ဖုန်း camera ကို သုံးချင်ရင် Phone URL ကို browser မှာဖွင့်")
    print("  WiFi/hotspot ပြောင်းရင် server ကို ပြန် restart လုပ်ပါ —")
    print("  IP အသစ်အတွက် cert နဲ့ URL ကို အလိုအလျောက် ပြန်ထုတ်ပေးပါမယ်")
    print("=" * 68)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        with LOCK:
            for d in DEVICES.values():
                if d["rec"] is not None:
                    d["rec"].stop()
                    d["rec"] = None
        print("\n[+] OwnCam stopped. Live frames were kept in RAM only; recordings are in recordings/.")


if __name__ == "__main__":
    main()
