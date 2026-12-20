#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MHT Cam — LAN camera discovery + live viewer (single file, stdlib only).

    python3 mhtcam.py                 # HTTPS on :8443 (self-signed cert)
    python3 mhtcam.py --http          # plain HTTP (viewer only, no phone capture)
    python3 mhtcam.py --port 9000 --password secret
    python3 mhtcam.py --subnet 192.168.1.0/24
    python3 mhtcam.py --selftest

What it does
  * sweeps the local subnet (TCP connect + ARP + ONVIF WS-Discovery), fingerprints
    cameras (Hikvision / Dahua / XMEye / Axis / Reolink / generic RTSP),
  * connects to a camera with ffmpeg, keeps the newest JPEG in RAM and serves it
    as an MJPEG stream to the browser,
  * stores cameras (and their credentials, sealed) in data/cams.json,
  * protects everything behind a single admin password + signed session cookie.

Only run it on networks you own or are authorised to assess.
"""

import argparse
import base64
import concurrent.futures
import hashlib
import hmac
import ipaddress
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

VERSION = "1.0.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------
# Globals (set in main)
# --------------------------------------------------------------------------
DATA_DIR = os.path.join(BASE_DIR, "data")
SECRET_KEY = b""
ADMIN_PASS = ""
TLS_ON = True
FFMPEG = None
COOKIE = "mhtcam_session"
SESSION_TTL = 7 * 86400
VIEWER_ALLOWED = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

STREAM_FPS = 8
MAX_BODY = 64 * 1024

SCAN_PORTS = [80, 81, 88, 554, 8000, 8001, 8080, 8554, 37777, 34567]

# --------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------
def log(msg):
    print(msg, flush=True)


def clean_text(raw, limit=40):
    """Free-text label (camera name / room). Keeps Unicode (incl. Myanmar marks),
    drops control characters and HTML/quote characters; the UI escapes on render."""
    txt = re.sub(r"[\x00-\x1f\x7f<>\"'`&]", "", str(raw or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:limit]


def jpeg_size(buf):
    """(width, height) from a JPEG SOF marker."""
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


def ip_key(ip):
    try:
        return struct.unpack(">I", socket.inet_aton(ip))[0]
    except OSError:
        return 0


def in_net(addr, net):
    try:
        return ipaddress.ip_address(addr) in net
    except ValueError:
        return False


def run_cmd(cmd, timeout=4):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=timeout, text=True)
        return p.stdout or ""
    except Exception:
        return ""


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def default_iface():
    if sys.platform == "darwin":
        m = re.search(r"interface:\s*(\S+)", run_cmd(["route", "-n", "get", "default"]))
        if m:
            return m.group(1)
    else:
        try:
            with open("/proc/net/route") as f:
                for line in f.read().splitlines()[1:]:
                    parts = line.split()
                    if len(parts) > 2 and parts[1] == "00000000":
                        return parts[0]
        except OSError:
            pass
    return ""


def iface_ipv4(iface):
    """(ip, prefix_len) for an interface, or (None, 24)."""
    if not iface:
        return None, 24
    if sys.platform == "darwin":
        out = run_cmd(["ifconfig", iface])
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-fA-F]+)", out)
        if m:
            return m.group(1), bin(int(m.group(2), 16)).count("1")
    else:
        out = run_cmd(["ip", "-4", "-o", "addr", "show", "dev", iface])
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/(\d+)", out)
        if m:
            return m.group(1), int(m.group(2))
    return None, 24


def resolve_target(subnet_arg):
    """Return (IPv4Network or None, error message)."""
    if subnet_arg:
        try:
            net = ipaddress.ip_network(subnet_arg, strict=False)
        except ValueError:
            return None, "subnet မမှန်ပါ — ဥပမာ 192.168.1.0/24"
        if net.version != 4:
            return None, "IPv4 subnet ပဲ ခွင့်ပြုပါတယ်"
        if net.prefixlen < 22:
            return None, "subnet က /22 ထက် မကျယ်ရပါ — /24 သုံးပါ"
        if not (net.is_private or net.is_link_local):
            return None, "private range ပဲ ခွင့်ပြုပါတယ် (10.x / 172.16-31.x / 192.168.x)"
        return net, ""
    iface = default_iface()
    ip, prefix = iface_ipv4(iface)
    if not ip:
        ip = local_ip()
        prefix = 24
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return None, "local IP မရှာနိုင်ပါ"
    if not (a.is_private or a.is_loopback):
        return None, "ဒီ machine က LAN ပေါ်မှာ မရှိပါ (%s) — --subnet နဲ့ ကိုယ်တိုင်ပေးပါ" % ip
    prefix = max(int(prefix or 24), 22)
    return ipaddress.ip_network("%s/%d" % (ip, prefix), strict=False), ""


def read_arp():
    table = {}
    if os.path.exists("/proc/net/arp"):
        try:
            with open("/proc/net/arp") as f:
                for line in f.read().splitlines()[1:]:
                    parts = line.split()
                    if len(parts) >= 4 and parts[3] != "00:00:00:00:00:00":
                        table[parts[0]] = parts[3].lower()
        except OSError:
            pass
        return table
    out = run_cmd(["arp", "-an"])
    for m in re.finditer(r"\((\d+\.\d+\.\d+\.\d+)\)\s+at\s+([0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5})", out):
        mac = ":".join(p.zfill(2) for p in m.group(2).lower().split(":"))
        table[m.group(1)] = mac
    return table


# --------------------------------------------------------------------------
# OUI → vendor (short table, camera vendors + common LAN vendors)
# --------------------------------------------------------------------------
OUI = {
    "44:19:B6": "Hikvision", "C0:56:E3": "Hikvision", "BC:AD:28": "Hikvision",
    "4C:BD:8F": "Hikvision", "54:C4:15": "Hikvision", "28:57:BE": "Hikvision",
    "3C:EF:8C": "Dahua", "90:02:A9": "Dahua", "E0:50:8B": "Dahua",
    "8C:E7:48": "Dahua", "38:AF:29": "Dahua", "4C:11:BF": "Dahua",
    "00:1A:11": "Google", "AC:CC:8E": "Axis", "B8:A4:4F": "Axis",
    "EC:71:DB": "Reolink", "60:A4:23": "Reolink", "00:1B:63": "Apple",
    "3C:07:54": "Apple", "F0:18:98": "Apple", "8C:85:90": "Apple",
    "8C:77:12": "Samsung", "5C:0A:5B": "Samsung", "64:CC:2E": "Xiaomi",
    "78:11:DC": "Xiaomi", "B8:27:EB": "Raspberry Pi", "DC:A6:32": "Raspberry Pi",
    "24:0A:C4": "Espressif", "30:AE:A4": "Espressif", "84:F3:EB": "Espressif",
    "50:02:91": "Espressif", "A4:CF:12": "Espressif",
    "B0:4E:26": "TP-Link", "50:C7:BF": "TP-Link", "EC:08:6B": "TP-Link",
    "04:D9:F5": "ASUS", "2C:56:DC": "ASUS", "A0:40:A0": "Netgear",
    "C0:3F:0E": "Netgear", "C8:BE:19": "D-Link", "48:8F:5A": "Routerboard",
    "18:B4:30": "Nest", "44:65:0D": "Amazon", "F4:F5:D8": "Google",
    "00:1C:42": "Parallels VM", "08:00:27": "VirtualBox VM", "00:50:56": "VMware VM",
}
CAM_VENDORS = {"Hikvision", "Dahua", "Axis", "Reolink", "Uniview", "Vivotek", "XMeye"}
CAM_STRONG = ("hikvision", "dahua", "ipcam", "ip camera", "ipcamera", "network camera",
              "netcam", "webcam", "dvr", "nvr", "onvif", "isapi", "reolink", "vivotek",
              "uniview", "hanwha", "xmeye", "dnvrs", "app-webs", "uc-httpd", "hi3518",
              "hi3516", "hi3519", "gk7205", "cctv", "surveillance", "video server")
CAM_WEAK = ("goahead", "boa/", "mini_httpd", "mjpeg", "multipart/x-mixed-replace", "rtsp")


def vendor_of(mac):
    return OUI.get((mac or "")[:8].upper(), "")


def guess_vendor(oui_vendor, server, title, realm):
    hay = " ".join([oui_vendor or "", server or "", title or "", realm or ""]).lower()
    for key, name in (("hikvision", "Hikvision"), ("dahua", "Dahua"), ("xmeye", "XMeye"),
                      ("axis", "Axis"), ("reolink", "Reolink"), ("uniview", "Uniview"),
                      ("vivotek", "Vivotek"), ("tp-link", "TP-Link"), ("espressif", "Espressif")):
        if key in hay:
            return name
    if "live555" in hay:
        return "Generic RTSP"
    return oui_vendor or ""


# --------------------------------------------------------------------------
# Crypto: sealing + sessions
# --------------------------------------------------------------------------
def load_secret():
    path = os.path.join(DATA_DIR, "secret.key")
    try:
        k = open(path, "rb").read()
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


def load_admin_pass():
    path = os.path.join(DATA_DIR, "admin.pass")
    try:
        pw = open(path, encoding="utf-8").read().strip()
        if len(pw) >= 6:
            return pw
    except OSError:
        pass
    pw = secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(pw)
        os.chmod(path, 0o600)
    except OSError:
        pass
    return pw


def _keystream(n, salt):
    out = b""
    i = 0
    while len(out) < n:
        out += hmac.new(SECRET_KEY, b"seal" + salt + struct.pack(">I", i), hashlib.sha256).digest()
        i += 1
    return out[:n]


def seal(text):
    """Encrypt + authenticate a short string (HMAC-SHA256 keystream + 16-byte tag)."""
    if not text:
        return ""
    if not SECRET_KEY:
        return text
    raw = text.encode("utf-8")
    salt = secrets.token_bytes(16)
    ct = bytes(a ^ b for a, b in zip(raw, _keystream(len(raw), salt)))
    tag = hmac.new(SECRET_KEY, b"tag" + salt + ct, hashlib.sha256).digest()[:16]
    return "enc1:" + base64.urlsafe_b64encode(salt + tag + ct).decode()


def unseal(blob):
    if not blob:
        return ""
    if not isinstance(blob, str) or not blob.startswith("enc1:"):
        return blob if isinstance(blob, str) else ""
    if not SECRET_KEY:
        return ""
    try:
        raw = base64.urlsafe_b64decode(blob[5:].encode())
    except (ValueError, TypeError):
        return ""
    if len(raw) < 33:
        return ""
    salt, tag, ct = raw[:16], raw[16:32], raw[32:]
    good = hmac.new(SECRET_KEY, b"tag" + salt + ct, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, good):
        return ""
    return bytes(a ^ b for a, b in zip(ct, _keystream(len(ct), salt))).decode("utf-8", "replace")


def make_session(ttl=SESSION_TTL):
    exp = int(time.time()) + ttl
    payload = "v1.%d" % exp
    sig = hmac.new(SECRET_KEY, payload.encode(), hashlib.sha256).hexdigest()
    return "%s.%s" % (payload, sig)


def check_session(token):
    try:
        ver, exp, sig = (token or "").split(".")
    except ValueError:
        return False
    payload = "%s.%s" % (ver, exp)
    good = hmac.new(SECRET_KEY, payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good):
        return False
    try:
        return int(exp) > time.time()
    except ValueError:
        return False


# --------------------------------------------------------------------------
# Camera URLs
# --------------------------------------------------------------------------
def mask_url(u):
    return re.sub(r"^([a-z][a-z0-9+.-]*://)([^:/@]+):[^@]*@", r"\1\2:***@", u or "", flags=re.I)


def camera_url_allowed(url):
    """SSRF guard: only rtsp(s)/http(s) URLs on LAN addresses are accepted."""
    if not re.match(r"^(rtsps?|https?)://", url or "", re.I):
        return False, "rtsp:// နဲ့ စရမယ်"
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False, "URL မမှန်ပါ"
    if not host:
        return False, "URL မမှန်ပါ"
    if host.lower() == "localhost":
        return True, ""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return False, "host ကို မရှာနိုင်ပါ"
    blocked = {"169.254.169.254", "169.254.170.2", "100.100.100.200", "192.0.0.192", "fd00:ec2::254"}
    for info in infos:
        try:
            a = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False, "host မမှန်ပါ"
        if str(a) in blocked:
            return False, "metadata endpoint ကို ခွင့်မပြုပါ"
        if not (a.is_private or a.is_loopback or a.is_link_local):
            return False, "LAN IP ပဲ ခွင့်ပြုပါတယ် — public host ကို မချိတ်ရပါ"
    return True, ""


# --------------------------------------------------------------------------
# Anonymous (no-password) cameras
#
# Some cameras are deliberately or accidentally configured to serve a stream
# without authentication. Those can be viewed with empty credentials — that is
# not a bypass, it is simply the camera's own configuration. Anything that
# answers 401/403 is left alone: this code never guesses passwords, never
# replays default credentials and never exploits a firmware bug.
# --------------------------------------------------------------------------
HTTP_SNAP_PATHS = [
    "/snapshot.jpg", "/image/jpeg.cgi", "/cgi-bin/snapshot.cgi",
    "/cgi-bin/snapshot.cgi?channel=1", "/ISAPI/Streaming/channels/101/picture",
    "/ISAPI/Streaming/channels/102/picture", "/axis-cgi/jpg/image.cgi",
    "/video.mjpg", "/mjpg/video.mjpg", "/videostream.cgi", "/snap.jpg",
    "/jpg/image.jpg", "/onvif-http/snapshot", "/live.snapshot", "/tmpfs/auto.jpg",
]


def rtsp_describe(ip, port, path, timeout=1.2):
    """Unauthenticated RTSP DESCRIBE → (status_code, sdp_snippet)."""
    url = "rtsp://%s:%d%s" % (ip, port, path)
    req = ("DESCRIBE %s RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: mhtcam/%s\r\n"
           "Accept: application/sdp\r\n\r\n" % (url, VERSION)).encode()
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(req)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 8192:
                c = s.recv(2048)
                if not c:
                    break
                data += c
    except OSError:
        return 0, ""
    head, _, body = data.partition(b"\r\n\r\n")
    m = re.match(r"RTSP/\d\.\d (\d{3})", head.decode("latin1", "replace"))
    return (int(m.group(1)) if m else 0), body[:200].decode("latin1", "replace")


def anonymous_rtsp(ip, vendor="", quality="main", port=554):
    """Return an rtsp:// URL the camera serves with NO credentials, or "".

    Stops at the first 401/403: a camera that asks for a password is reported
    as protected and is not probed further.
    """
    for cand in rtsp_candidates(ip, "", "", vendor, quality):
        parts = urlsplit(cand)
        path = parts.path + ("?" + parts.query if parts.query else "")
        code, _ = rtsp_describe(ip, port, path or "/")
        if code == 200:
            return "rtsp://%s:%d%s" % (ip, port, path or "/")
        if code in (401, 403):
            return ""
    return ""


def http_get_raw(url, timeout=3.0, max_bytes=2 * 1024 * 1024):
    """Minimal HTTP(S) GET over a socket → (status, body, content_type)."""
    try:
        u = urlsplit(url)
        host = u.hostname
        if not host:
            return 0, b"", ""
        port = u.port or (443 if u.scheme == "https" else 80)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        raw = socket.create_connection((host, port), timeout=timeout)
        if u.scheme == "https":
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            raw = ctx.wrap_socket(raw, server_hostname=host)
        raw.settimeout(timeout)
        req = ("GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: mhtcam/%s\r\n"
               "Accept: */*\r\nConnection: close\r\n\r\n" % (path, host, VERSION))
        raw.sendall(req.encode())
        data = b""
        while len(data) < max_bytes:
            try:
                c = raw.recv(65536)
            except socket.timeout:
                break
            if not c:
                break
            data += c
        raw.close()
    except (OSError, ssl.SSLError, ValueError):
        return 0, b"", ""
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin1", "replace").split("\r\n")
    m = re.match(r"HTTP/\d\.\d (\d{3})", lines[0] if lines else "")
    code = int(m.group(1)) if m else 0
    ctype = ""
    for ln in lines[1:]:
        if ln.lower().startswith("content-type:"):
            ctype = ln.split(":", 1)[1].strip().lower()
    return code, body, ctype


def anonymous_snapshot(ip, ports=(80, 8080, 8000)):
    """Find an HTTP snapshot / MJPEG endpoint the camera serves without auth."""
    for port in ports:
        if not tcp_open(ip, port, 0.3):
            continue
        for path in HTTP_SNAP_PATHS:
            url = "http://%s:%d%s" % (ip, port, path)
            code, body, ctype = http_get_raw(url, timeout=2.0)
            if code in (401, 403):
                break                      # this port wants a login — stop knocking
            if code == 200 and ("multipart" in ctype or body[:2] == b"\xff\xd8"):
                return {"url": url, "kind": "mjpeg" if "multipart" in ctype else "jpeg"}
    return None


def probe_anonymous(ip, vendor="", quality="main"):
    """Look for a stream the camera already exposes without a password.

    → {"url": ..., "via": "rtsp" | "http-jpeg" | "http-mjpeg"} or None.
    """
    if tcp_open(ip, 554, 0.4):
        url = anonymous_rtsp(ip, vendor, quality)
        if url:
            return {"url": url, "via": "rtsp"}
    snap = anonymous_snapshot(ip)
    if snap:
        return {"url": snap["url"], "via": "http-" + snap["kind"]}
    return None


def rtsp_candidates(ip, user="", pwd="", vendor="", quality="main"):
    cred = ("%s:%s@" % (quote(user, safe=""), quote(pwd or "", safe=""))) if user else ""
    base = "rtsp://%s%s:554" % (cred, ip)
    xm = "/user=%s&password=%s&channel=1&stream=%d.sdp?" % (
        quote(user or "admin", safe=""), quote(pwd or "", safe=""), 0 if quality != "sub" else 1)
    if quality == "sub":
        common = ["/Streaming/Channels/102", "/cam/realmonitor?channel=1&subtype=1", xm,
                  "/live/ch1", "/h264/ch1/sub/av_stream", "/stream2", "/1/2", "/12",
                  "/video2", "/onvif2", "/media/video2", "/"]
    else:
        common = ["/Streaming/Channels/101", "/cam/realmonitor?channel=1&subtype=0", xm,
                  "/live/ch0", "/h264/ch1/main/av_stream", "/stream1", "/live.sdp",
                  "/1", "/11", "/video1", "/onvif1", "/media/video1", "/"]
    v = (vendor or "").lower()
    if "dahua" in v:
        order = [common[1]] + [c for c in common if c != common[1]]
    elif "hikvision" in v:
        order = [common[0]] + [c for c in common if c != common[0]]
    elif "xmeye" in v or "generic rtsp" in v:
        order = [common[2]] + [c for c in common if c != common[2]]
    else:
        order = common
    return [base + c for c in order]


def build_urls(rec):
    if rec.get("custom_url"):
        return [rec["custom_url"]]
    ip, user, pwd = rec["ip"], rec.get("user", ""), rec.get("pass", "")
    if rec.get("path"):
        cred = ("%s:%s@" % (quote(user, safe=""), quote(pwd, safe=""))) if user else ""
        p = rec["path"] if rec["path"].startswith("/") else "/" + rec["path"]
        return ["rtsp://%s%s:554%s" % (cred, ip, p)]
    return rtsp_candidates(ip, user, pwd, rec.get("vendor", ""), rec.get("quality", "main"))


# --------------------------------------------------------------------------
# Auth-failure guard (never walk 10 passwords into a camera: it locks accounts)
# --------------------------------------------------------------------------
AUTH_TEXT = {
    "401": "password မှားနေတယ် — user/pass ပြန်စစ်ပါ",
    "403": "camera က account ကို lock လုပ်ထားတယ် — ခဏစောင့်ပါ",
    "404": "stream path မမှန်ပါ",
    "net": "camera နဲ့ မချိတ်နိုင်ပါ — WiFi / IP စစ်ပါ",
    "empty": "stream မရပါ — path / user / password စစ်ပါ",
}
AUTH_FAILS = {}
AUTH_LOCK = {}


def auth_left(cid):
    g = AUTH_LOCK.get(cid)
    if not g:
        return 0
    left = int(g[0] - time.time())
    if left <= 0:
        AUTH_LOCK.pop(cid, None)
        return 0
    return left


def note_fail(cid, code):
    now = time.time()
    lst = [t for t in AUTH_FAILS.get(cid, []) if now - t < 600]
    lst.append(now)
    AUTH_FAILS[cid] = lst
    wait = 300 if code == "403" else 60
    if len(lst) >= 3:
        wait = max(wait, 300)
    AUTH_LOCK[cid] = (now + wait, code)


def auth_gate(cid, fresh=False):
    now = time.time()
    lst = [t for t in AUTH_FAILS.get(cid, []) if now - t < 600]
    AUTH_FAILS[cid] = lst
    left = auth_left(cid)
    if left:
        return False, left
    if fresh and len(lst) >= 3:
        return False, 300
    return True, 0


def auth_kind(text):
    t = (text or "").lower()
    if re.search(r"\b401\b|unauthori[sz]ed|authorization failed|auth(entication)? failed", t):
        return "401"
    if re.search(r"\b403\b|forbidden|access denied|permission denied", t):
        return "403"
    if re.search(r"\b404\b|not found|stream not found|no such", t):
        return "404"
    if re.search(r"refused|unreachable|no route|timed out|timeout|network is down|"
                 r"failed to resolve|connection reset|broken pipe|end of file", t):
        return "net"
    if re.search(r"invalid data found|could not find codec|unspecified size", t):
        return "fmt"
    if re.search(r"461|unsupported transport|method not valid", t):
        return "transport"
    return ""


# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------
EVENTS = []
EV_LOCK = threading.Lock()


def add_event(kind, msg):
    with EV_LOCK:
        EVENTS.append({"t": round(time.time(), 1), "kind": kind, "msg": str(msg)[:120]})
        del EVENTS[:-100]


# --------------------------------------------------------------------------
# Camera worker: one thread per camera running ffmpeg → newest JPEG in RAM
# --------------------------------------------------------------------------
class Cam:
    def __init__(self, rec):
        self.rec = rec
        self.id = rec["id"]
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.jpeg = None
        self.seq = 0
        self.ts = 0.0
        self.frames = 0
        self.fps = 0.0
        self.w = 0
        self.h = 0
        self.recent = []
        self.state = "connecting"
        self.err = ""
        self.auth_code = ""
        self.working_url = ""
        self.proc = None
        self.th = None

    # -- lifecycle ---------------------------------------------------------
    def start(self):
        self.stop_evt.clear()
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def stop(self):
        self.stop_evt.set()
        p = self.proc
        if p and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
        if self.th and self.th is not threading.current_thread():
            self.th.join(timeout=4)
        p = self.proc
        if p and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    def snapshot(self):
        with self.lock:
            return self.jpeg, self.seq, self.ts

    def _set_state(self, state, err=""):
        with self.lock:
            if state == "live":
                return
            self.state = state
            self.err = err or ""

    def _frame(self, jpg):
        now = time.time()
        w, h = jpeg_size(jpg)
        with self.lock:
            self.jpeg = jpg
            self.seq += 1
            self.ts = now
            self.frames += 1
            if w and h:
                self.w, self.h = w, h
            self.recent.append(now)
            self.recent = [t for t in self.recent if now - t <= 3.0]
            if len(self.recent) >= 2 and self.recent[-1] > self.recent[0]:
                self.fps = round((len(self.recent) - 1) / (self.recent[-1] - self.recent[0]), 1)
            if self.state != "live":
                self.state = "live"
                self.err = ""

    def info(self):
        with self.lock:
            now = time.time()
            return {
                "state": self.state,
                "error": self.err,
                "frames": self.frames,
                "fps": self.fps,
                "width": self.w,
                "height": self.h,
                "last_frame_ago": round(now - self.ts, 1) if self.ts else None,
                "online": self.state == "live" and (now - self.ts) < 8.0,
            }

    # -- supervisor --------------------------------------------------------
    def _run(self):
        urls = list(self.rec.get("urls") or [])
        if not urls:
            self._set_state("error", "URL မရှိပါ")
            return
        if self.rec.get("http_snap"):
            self._run_http(urls[0])
            return
        idx = 0
        backoff = 1.5
        ever = False
        while not self.stop_evt.is_set():
            url = urls[idx % len(urls)]
            self._set_state("connecting")
            ok, code, err = self._stream(url)
            if self.stop_evt.is_set():
                break
            if ok:
                ever = True
                backoff = 1.5
                self.working_url = url
                self.stop_evt.wait(0.8)
                continue
            if code in ("401", "403"):
                self.auth_code = code
                note_fail(self.id, code)
                self._set_state("auth", AUTH_TEXT[code])
                return
            if code == "net":
                self._set_state("offline" if ever else "connecting",
                                err or "camera နဲ့ မချိတ်နိုင်ပါ — WiFi/IP စစ်ပါ")
                self.stop_evt.wait(backoff)
                backoff = min(20.0, backoff * 1.6)
                continue
            # 404 / format / transport / empty: the path is wrong for this camera
            if not ever and len(urls) > 1:
                idx += 1
                if idx % len(urls) == 0:
                    self._set_state("error", "stream မရပါ — path/user/pass စစ်ပါ")
                    return
                continue
            self._set_state("error", err or AUTH_TEXT["empty"])
            return
        self._set_state("offline", "")

    def _run_http(self, url):
        """Poll an HTTP snapshot / MJPEG endpoint (no ffmpeg needed)."""
        backoff = 1.0
        while not self.stop_evt.is_set():
            code, body, ctype = http_get_raw(url, timeout=3.0)
            if code == 200 and body[:2] == b"\xff\xd8":
                self.working_url = url
                self._frame(body)
                backoff = 1.0
                self.stop_evt.wait(0.5)
                continue
            if code in (401, 403):
                self._set_state("auth", AUTH_TEXT["403" if code == 403 else "401"])
                return
            self._set_state("offline", "snapshot မရပါ — %s" % (
                ("HTTP %d" % code) if code else "connection failed"))
            self.stop_evt.wait(backoff)
            backoff = min(15.0, backoff * 1.6)
        self._set_state("offline", "")

    def _stream(self, url):
        if not FFMPEG:
            return False, "noffmpeg", "ffmpeg မရှိပါ — brew install ffmpeg"
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin"]
        if url.lower().startswith("rtsp"):
            # -timeout bounds the TCP I/O (incl. connect); -rw_timeout bounds reads
            cmd += ["-rtsp_transport", "tcp", "-timeout", "10000000"]
        else:
            # file / http sources would otherwise be decoded as fast as the CPU
            # allows; -re reads them at their native frame rate
            cmd += ["-re"]
        cmd += ["-rw_timeout", "10000000", "-probesize", "500000", "-analyzeduration", "1000000",
                "-i", url, "-an", "-vf", "fps=%d,scale='min(1280,iw)':-2" % STREAM_FPS,
                "-c:v", "mjpeg", "-q:v", "5", "-f", "mjpeg", "pipe:1"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 stdin=subprocess.DEVNULL, bufsize=0)
        except OSError as e:
            return False, "net", str(e)
        self.proc = p
        err_lines = []

        def drain():
            for line in iter(p.stderr.readline, b""):
                s = line.decode("utf-8", "replace").strip()
                if s:
                    err_lines.append(s)
                    del err_lines[:-3]

        te = threading.Thread(target=drain, daemon=True)
        te.start()
        buf = b""
        got = 0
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
                    got += 1
                    self._frame(jpg)
        except Exception as e:
            err_lines.append(str(e))
        finally:
            if p.poll() is None:
                try:
                    p.terminate()
                except OSError:
                    pass
                try:
                    p.wait(timeout=3)
                except Exception:
                    try:
                        p.kill()
                    except OSError:
                        pass
            self.proc = None
            try:
                p.stdout.close()
                p.stderr.close()
            except Exception:
                pass
            try:
                te.join(timeout=1.0)
            except Exception:
                pass
        if self.stop_evt.is_set():
            return got > 0, "", ""
        text = " | ".join(err_lines)
        if got > 0:
            return True, "", text
        code = auth_kind(text)
        return False, code or "empty", text or AUTH_TEXT["empty"]


# --------------------------------------------------------------------------
# Registry (data/cams.json, credentials sealed)
# --------------------------------------------------------------------------
CAMS = {}                      # id -> {"rec": rec, "worker": Cam}
REG_LOCK = threading.RLock()


def cams_file():
    return os.path.join(DATA_DIR, "cams.json")


def save_registry():
    with REG_LOCK:
        rows = []
        for ent in CAMS.values():
            r = ent["rec"]
            rows.append({
                "id": r["id"], "ip": r["ip"], "name": r["name"], "room": r["room"],
                "vendor": r["vendor"], "quality": r["quality"],
                "user": seal(r.get("user", "")), "pass": seal(r.get("pass", "")),
                "custom_url": seal(r.get("custom_url", "")), "path": seal(r.get("path", "")),
                "http_snap": bool(r.get("http_snap")),
            })
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = cams_file() + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        os.replace(tmp, cams_file())
    except OSError as e:
        log("[!] cams.json save failed: %s" % e)


def load_registry(start=True):
    try:
        with open(cams_file(), encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return
    for it in rows if isinstance(rows, list) else []:
        try:
            ip = str(it.get("ip") or "").strip()
            if not ip:
                continue
            rec = {
                "id": it.get("id") or cam_id(ip),
                "ip": ip,
                "name": clean_text(it.get("name") or ip) or ip,
                "room": clean_text(it.get("room") or "", 24),
                "vendor": clean_text(it.get("vendor") or "", 30),
                "quality": "sub" if it.get("quality") == "sub" else "main",
                "user": unseal(it.get("user") or ""),
                "pass": unseal(it.get("pass") or ""),
                "custom_url": unseal(it.get("custom_url") or ""),
                "path": unseal(it.get("path") or ""),
                "http_snap": bool(it.get("http_snap")),
            }
            rec["urls"] = build_urls(rec)
            cam = Cam(rec)
            with REG_LOCK:
                CAMS[rec["id"]] = {"rec": rec, "worker": cam}
            if start:
                cam.start()
        except Exception as e:
            log("[!] skip saved camera: %s" % e)


def cam_id(ip):
    return "cam-" + re.sub(r"[^0-9A-Za-z]+", "-", ip).strip("-")


def cam_public(rec, worker):
    info = worker.info()
    return {
        "id": rec["id"], "ip": rec["ip"], "name": rec["name"], "room": rec["room"],
        "vendor": rec["vendor"], "quality": rec["quality"], "user": rec.get("user", ""),
        "url": mask_url(worker.working_url or (rec["urls"][0] if rec.get("urls") else "")),
        "wait": auth_left(rec["id"]), **info,
    }


def list_cams():
    with REG_LOCK:
        items = [(e["rec"], e["worker"]) for e in CAMS.values()]
    out = [cam_public(rec, w) for rec, w in items]
    out.sort(key=lambda c: ((c["room"] or "\uffff") + "|" + (c["name"] or c["ip"])).lower())
    return out


def put_cam(rec, start=True):
    """Create/replace a camera worker and persist the registry."""
    with REG_LOCK:
        old = CAMS.get(rec["id"])
        cam = Cam(rec)
        CAMS[rec["id"]] = {"rec": rec, "worker": cam}
    if old:
        old["worker"].stop()
    if start:
        cam.start()
    save_registry()
    return cam


def remove_cam(cid):
    with REG_LOCK:
        ent = CAMS.pop(cid, None)
    if not ent:
        return False
    ent["worker"].stop()
    save_registry()
    add_event("cam", "removed %s" % cid)
    return True


def stop_all():
    with REG_LOCK:
        workers = [e["worker"] for e in CAMS.values()]
    for w in workers:
        w.stop()


# --------------------------------------------------------------------------
# Network discovery
# --------------------------------------------------------------------------
def tcp_open(ip, port, timeout=0.35):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def tcp_sweep(hosts, ports, workers=256, timeout=0.35):
    """{ip: [open ports]} via parallel TCP connects (no root, no ICMP)."""
    tasks = [(h, p) for h in hosts for p in ports]
    hits = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(tcp_open, h, p, timeout): (h, p) for h, p in tasks}
        for f in concurrent.futures.as_completed(futs):
            h, p = futs[f]
            try:
                if f.result():
                    hits.setdefault(h, []).append(p)
            except Exception:
                pass
    return {h: sorted(ps) for h, ps in hits.items()}


def http_probe(ip, port, timeout=1.5):
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.settimeout(timeout)
            req = ("GET / HTTP/1.0\r\nHost: %s:%d\r\nUser-Agent: mhtcam/%s\r\n"
                   "Accept: */*\r\nConnection: close\r\n\r\n" % (ip, port, VERSION))
            s.sendall(req.encode())
            buf = b""
            while len(buf) < 16384:
                try:
                    c = s.recv(4096)
                except socket.timeout:
                    break
                if not c:
                    break
                buf += c
                if b"\r\n\r\n" in buf and len(buf) >= 6000:
                    break
    except OSError:
        return None
    head, _, body = buf.partition(b"\r\n\r\n")
    lines = head.decode("latin1", "replace").split("\r\n")
    m = re.match(r"HTTP/\d\.\d (\d{3})", lines[0] if lines else "")
    if not m:
        return None
    headers = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    title = ""
    tm = re.search(rb"<title[^>]*>(.*?)</title>", body[:16000], re.I | re.S)
    if tm:
        title = re.sub(r"\s+", " ", tm.group(1).decode("utf-8", "replace")).strip()[:80]
    realm = ""
    rm = re.search(r'realm="([^"]*)"', headers.get("www-authenticate", ""), re.I)
    if rm:
        realm = rm.group(1)[:60]
    return {"status": int(m.group(1)), "server": headers.get("server", "")[:60],
            "title": title, "realm": realm}


def rtsp_probe(ip, port, timeout=1.5):
    req = ("OPTIONS rtsp://%s:%d/ RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: mhtcam/%s\r\n\r\n"
           % (ip, port, VERSION))
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(req.encode())
            data = s.recv(2048)
    except OSError:
        return None
    text = data.decode("latin1", "replace")
    m = re.match(r"RTSP/\d\.\d (\d{3})", text)
    if not m:
        return None
    srv = re.search(r"(?im)^server:\s*(.+?)\r?$", text)
    return {"status": int(m.group(1)), "server": srv.group(1).strip()[:60] if srv else ""}


def onvif_discover(timeout=1.8):
    """WS-Discovery multicast probe → {ip: [xaddr, ...]}."""
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        '<e:Header><w:MessageID>uuid:%s</w:MessageID>'
        '<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
        '<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>'
        '</e:Header><e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe>'
        '</e:Body></e:Envelope>'
        % ("00000000-0000-4000-8000-%012d" % (int(time.time()) % 10 ** 12))
    ).encode()
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.4)
        s.sendto(body, ("239.255.255.250", 3702))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = s.recvfrom(8192)
            except socket.timeout:
                continue
            txt = data.decode("utf-8", "replace")
            for m in re.finditer(r"<[^>]*XAddrs[^>]*>([^<]+)<", txt):
                found.setdefault(addr[0], []).extend(a for a in m.group(1).split() if a.startswith("http"))
    except OSError:
        pass
    finally:
        s.close()
    return found


def classify(ports, vendor, server, title, realm, rtsp):
    """→ (kind, score, notes). Camera when score >= 2."""
    notes = []
    score = 0
    if rtsp:
        score += 3
        notes.append("RTSP %d%s" % (rtsp["status"], (" · " + rtsp["server"]) if rtsp["server"] else ""))
    elif 554 in ports or 8554 in ports:
        score += 2
        notes.append("RTSP port")
    if 37777 in ports:
        score += 3
        notes.append("Dahua TCP 37777")
    if 34567 in ports:
        score += 3
        notes.append("XMEye TCP 34567")
    hay = " ".join([vendor or "", server or "", title or "", realm or ""]).lower()
    if any(w in hay for w in CAM_STRONG):
        score += 2
        notes.append("camera fingerprint")
    elif any(w in hay for w in CAM_WEAK):
        score += 1
    if vendor in CAM_VENDORS:
        score += 2
    if score >= 2:
        return "camera", score, notes
    if vendor in ("TP-Link", "Netgear", "D-Link", "ASUS", "Huawei", "ZTE", "Routerboard") or \
            any(w in hay for w in ("router", "gateway", "modem", "openwrt", "wi-fi", "wifi")):
        kind = "router"
    elif vendor in ("Apple", "Samsung", "Xiaomi"):
        kind = "phone"
    elif any(w in hay for w in ("printer", "canon", "epson", "brother")):
        kind = "printer"
    elif 22 in ports or 445 in ports or 3389 in ports:
        kind = "computer"
    else:
        kind = "device"
    return kind, score, notes


SCAN = {"running": False, "stage": "", "progress": 0, "found": [], "error": "",
        "subnet": "", "subnet_error": "", "at": 0.0, "count": 0}
SCAN_LOCK = threading.Lock()


def start_scan():
    with SCAN_LOCK:
        if SCAN["running"]:
            return False
        SCAN.update({"running": True, "stage": "စတင်နေသည်…", "progress": 0, "found": [],
                     "error": "", "at": 0.0, "count": 0})
    threading.Thread(target=_scan_thread, daemon=True).start()
    return True


def _scan_thread():
    try:
        net, err = resolve_target(SCAN.get("subnet_arg") or "")
        if err or net is None:
            raise RuntimeError(err or "subnet မမှန်ပါ")
        hosts = [str(h) for h in net.hosts()]
        SCAN["subnet"] = str(net)

        SCAN["stage"] = "ONVIF discovery"
        SCAN["progress"] = 2
        try:
            onvif = {k: v for k, v in onvif_discover(1.8).items() if in_net(k, net)}
        except Exception:
            onvif = {}

        SCAN["stage"] = "port sweep — host %d" % len(hosts)
        SCAN["progress"] = 8
        hits = tcp_sweep(hosts, SCAN_PORTS, workers=256, timeout=0.35)
        for h in onvif:
            hits.setdefault(h, [])
        arp = {k: v for k, v in read_arp().items() if in_net(k, net)}
        cand = sorted(hits, key=ip_key)

        SCAN["stage"] = "fingerprint — device %d" % len(cand)
        SCAN["progress"] = 30
        found = []

        def probe(h):
            ports = hits.get(h, [])
            rtsp = None
            http = None
            for p in (554, 8554):
                if p in ports:
                    r = rtsp_probe(h, p)
                    if r:
                        rtsp = dict(r, port=p)
                        break
            for p in (80, 8080, 8000, 81, 88, 8001):
                if p in ports:
                    r = http_probe(h, p)
                    if r:
                        http = dict(r, port=p)
                        break
            mac = arp.get(h, "")
            oui = vendor_of(mac) if mac else ""
            server = (http or {}).get("server", "") or (rtsp or {}).get("server", "")
            title = (http or {}).get("title", "")
            realm = (http or {}).get("realm", "")
            vendor = guess_vendor(oui, server, title, realm)
            kind, score, notes = classify(ports, vendor, server, title, realm, rtsp)
            if h in onvif:
                kind = "camera"
                score = max(score, 2)
                notes.append("ONVIF")
            if http:
                notes.append("HTTP %d" % http["status"])
            return {"ip": h, "mac": mac, "vendor": vendor, "kind": kind,
                    "is_camera": kind == "camera", "score": score, "ports": ports,
                    "server": server, "title": title, "notes": notes,
                    "rtsp_port": rtsp["port"] if rtsp else 0}

        done = 0
        total = max(1, len(cand))
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
            futs = [ex.submit(probe, h) for h in cand]
            for f in concurrent.futures.as_completed(futs):
                try:
                    found.append(f.result())
                except Exception:
                    pass
                done += 1
                SCAN["progress"] = 30 + int(65 * done / total)
        found.sort(key=lambda r: (not r["is_camera"], ip_key(r["ip"])))
        SCAN.update(found=found, count=len(found), progress=100,
                    stage="ပြီးပါပြီ — device %d" % len(found), at=time.time())
        add_event("scan", "%s — %d device, camera %d" % (
            net, len(found), sum(1 for r in found if r["is_camera"])))
    except Exception as e:
        SCAN["error"] = str(e)
        SCAN["stage"] = "မအောင်မြင်ပါ"
    finally:
        SCAN["running"] = False


# --------------------------------------------------------------------------
# TLS certificate
# --------------------------------------------------------------------------
def ensure_cert(ips):
    os.makedirs(DATA_DIR, exist_ok=True)
    cert = os.path.join(DATA_DIR, "cert.pem")
    key = os.path.join(DATA_DIR, "key.pem")
    meta = os.path.join(DATA_DIR, "cert.ips")
    want = ",".join(sorted(set(ips)))
    have = ""
    if os.path.exists(meta):
        try:
            have = open(meta, encoding="utf-8").read().strip()
        except OSError:
            have = ""
    if os.path.exists(cert) and os.path.exists(key) and have == want:
        return cert, key
    san = ",".join(["IP:%s" % ip for ip in sorted(set(ips))] + ["DNS:localhost"])
    cmd = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key,
           "-out", cert, "-days", "825", "-subj", "/CN=mhtcam.local",
           "-addext", "subjectAltName=%s" % san]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "openssl failed").strip().splitlines()[-1])
    try:
        os.chmod(key, 0o600)
        open(meta, "w", encoding="utf-8").write(want)
    except OSError:
        pass
    return cert, key


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "MhtCam/" + VERSION
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # -- low level ---------------------------------------------------------
    def _sec_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def _send(self, code, body, ctype, extra=None, csp=False):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._sec_headers()
        if csp:
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data: blob:; "
                             "style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        self.close_connection = True

    def _json(self, obj, code=200, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", extra)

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

    # -- request helpers ---------------------------------------------------
    def _cookie(self, name):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _authed(self):
        return check_session(self._cookie(COOKIE))

    def _client_ip(self):
        peer = (self.client_address[0] if self.client_address else "")[:45]
        if peer in VIEWER_ALLOWED:
            cf = self.headers.get("CF-Connecting-IP")
            if cf:
                return cf.strip()[:45]
            xff = self.headers.get("X-Forwarded-For")
            if xff:
                return xff.split(",")[0].strip()[:45]
        return peer

    def _read_body(self, limit=MAX_BODY):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if n < 0 or n > limit:
            return None
        return self.rfile.read(n) if n else b""

    def _read_json(self):
        raw = self._read_body()
        if raw is None:
            return None
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def _csrf_ok(self):
        return self.headers.get("X-Mhtcam") == "1"

    # -- GET ---------------------------------------------------------------
    def do_GET(self):
        parsed = urlsplit(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)

        if path == "/login":
            if self._authed():
                return self._redirect("/")
            return self._send(200, LOGIN_HTML, "text/html; charset=utf-8", csp=True)
        if path == "/":
            if not self._authed():
                return self._redirect("/login")
            return self._send(200, APP_HTML, "text/html; charset=utf-8", csp=True)
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if path == "/api/status":
            if not self._authed():
                return self._json({"ok": False, "error": "unauthorized"}, 401)
            return self._json({
                "ok": True, "version": VERSION, "ffmpeg": bool(FFMPEG), "tls": TLS_ON,
                "subnet": SCAN.get("subnet", ""), "subnet_error": SCAN.get("subnet_error", ""),
                "cams": list_cams(),
                "scan": {k: SCAN.get(k) for k in ("running", "stage", "progress", "count", "error", "at")},
                "events": EVENTS[-40:],
            })
        if path == "/api/scan":
            if not self._authed():
                return self._json({"ok": False, "error": "unauthorized"}, 401)
            with SCAN_LOCK:
                state = dict(SCAN)
            state["found"] = list(SCAN.get("found") or [])
            state["subnet_error"] = SCAN.get("subnet_error", "")
            return self._json({"ok": True, "scan": state})
        if path.startswith("/api/stream/"):
            if not self._authed():
                return self._send(403, "forbidden", "text/plain")
            return self._stream(unquote(path[len("/api/stream/"):]))
        if path.startswith("/api/snapshot/"):
            if not self._authed():
                return self._send(403, "forbidden", "text/plain")
            cid = unquote(path[len("/api/snapshot/"):])
            with REG_LOCK:
                ent = CAMS.get(cid)
            if not ent:
                return self._send(404, "no camera", "text/plain")
            jpeg, _, _ = ent["worker"].snapshot()
            if not jpeg:
                return self._send(404, "no frame yet", "text/plain")
            disp = "attachment" if (qs.get("dl") or [""])[0] == "1" else "inline"
            return self._send(200, jpeg, "image/jpeg",
                              {"Content-Disposition": '%s; filename="%s.jpg"' % (disp, re.sub(r"[^A-Za-z0-9_-]", "_", cid))})
        return self._send(404, "not found", "text/plain")

    # -- POST --------------------------------------------------------------
    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/login":
            return self._handle_login()
        if path == "/api/logout":
            c = "%s=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0" % COOKIE
            if TLS_ON:
                c += "; Secure"
            return self._json({"ok": True}, extra={"Set-Cookie": c})
        if not self._authed():
            return self._json({"ok": False, "error": "unauthorized"}, 401)
        if not self._csrf_ok():
            return self._json({"ok": False, "error": "missing X-Mhtcam header"}, 403)
        if path == "/api/scan":
            if SCAN.get("subnet_error"):
                return self._json({"ok": False, "error": SCAN["subnet_error"]}, 400)
            started = start_scan()
            return self._json({"ok": True, "started": started})
        if path == "/api/cams":
            return self._handle_add()
        m = re.fullmatch(r"/api/cams/([A-Za-z0-9._-]+)/reconnect", path)
        if m:
            return self._handle_reconnect(unquote(m.group(1)))
        return self._json({"ok": False, "error": "not found"}, 404)

    # -- PATCH / DELETE ----------------------------------------------------
    def do_PATCH(self):
        path = urlsplit(self.path).path
        if not self._authed():
            return self._json({"ok": False, "error": "unauthorized"}, 401)
        if not self._csrf_ok():
            return self._json({"ok": False, "error": "missing X-Mhtcam header"}, 403)
        m = re.fullmatch(r"/api/cams/([A-Za-z0-9._-]+)", path)
        if not m:
            return self._json({"ok": False, "error": "not found"}, 404)
        data = self._read_json() or {}
        cid = unquote(m.group(1))
        with REG_LOCK:
            ent = CAMS.get(cid)
            rec = ent["rec"] if ent else None
        if not rec:
            return self._json({"ok": False, "error": "camera မတွေ့ပါ"}, 404)
        if "name" in data:
            rec["name"] = clean_text(data.get("name"), 40) or rec["ip"]
        if "room" in data:
            rec["room"] = clean_text(data.get("room"), 24)
        restart = False
        if "quality" in data:
            q = "sub" if data.get("quality") == "sub" else "main"
            if q != rec["quality"]:
                rec["quality"] = q
                rec["urls"] = build_urls(rec)
                restart = True
        if restart:
            put_cam(rec)
        else:
            save_registry()
        with REG_LOCK:
            ent = CAMS.get(cid)
        return self._json({"ok": True, "cam": cam_public(ent["rec"], ent["worker"]) if ent else None})

    def do_DELETE(self):
        path = urlsplit(self.path).path
        if not self._authed():
            return self._json({"ok": False, "error": "unauthorized"}, 401)
        if not self._csrf_ok():
            return self._json({"ok": False, "error": "missing X-Mhtcam header"}, 403)
        m = re.fullmatch(r"/api/cams/([A-Za-z0-9._-]+)", path)
        if not m:
            return self._json({"ok": False, "error": "not found"}, 404)
        ok = remove_cam(unquote(m.group(1)))
        return self._json({"ok": ok} if ok else {"ok": False, "error": "camera မတွေ့ပါ"}, 200 if ok else 404)

    # -- handlers ----------------------------------------------------------
    def _handle_login(self):
        ip = self._client_ip()
        now = time.time()
        fails = LOGIN_FAILS.get(ip, [0, 0.0])
        if fails[1] > now:
            return self._json({"ok": False, "error": "အကြိမ်များစွာ မှားထားတယ် — ခဏစောင့်ပြီး ပြန်စမ်းပါ"}, 429)
        raw = self._read_body(4096) or b""
        pw = ""
        try:
            if "application/json" in (self.headers.get("Content-Type") or ""):
                pw = (json.loads(raw.decode("utf-8") or "{}").get("password") or "")
            else:
                pw = (parse_qs(raw.decode("utf-8", "replace")).get("password") or [""])[0]
        except (ValueError, UnicodeDecodeError, AttributeError):
            pw = ""
        if not ADMIN_PASS or not hmac.compare_digest(str(pw), ADMIN_PASS):
            fails[0] += 1
            if fails[0] >= 8:
                LOGIN_FAILS[ip] = [0, now + 60]
            else:
                LOGIN_FAILS[ip] = [fails[0], 0.0]
            return self._json({"ok": False, "error": "Password မှားနေတယ်"}, 401)
        LOGIN_FAILS.pop(ip, None)
        cookie = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (COOKIE, make_session(), SESSION_TTL)
        if TLS_ON:
            cookie += "; Secure"
        add_event("auth", "login from %s" % ip)
        return self._json({"ok": True}, extra={"Set-Cookie": cookie})

    def _handle_add(self):
        data = self._read_json()
        if data is None:
            return self._json({"ok": False, "error": "request ကြီးလွန်းတယ်"}, 413)
        ip = str(data.get("ip") or "").strip()
        if not re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", ip) or not all(0 <= int(x) <= 255 for x in ip.split(".")):
            return self._json({"ok": False, "error": "IP မမှန်ပါ"}, 400)
        if not (ipaddress.ip_address(ip).is_private or ipaddress.ip_address(ip).is_loopback):
            return self._json({"ok": False, "error": "LAN (private) IP ပဲ ထည့်လို့ရပါတယ်"}, 400)
        cid = cam_id(ip)
        if data.get("anonymous") in (True, 1, "1", "on", "true"):
            # look for a stream the camera already serves without a password
            vendor = clean_text(data.get("vendor"), 30)
            quality = "sub" if data.get("quality") == "sub" else "main"
            found = probe_anonymous(ip, vendor, quality)
            if not found:
                return self._json({"ok": False, "error":
                    "ဒီ camera က login တောင်းနေတယ် (သို့) stream မဖွင့်ထားပါ — password မသိဘဲ ကျော်လို့ မရပါ။ "
                    "ကိုယ်ပိုင် camera ဆိုရင် label/manual က default password ကြည့်ပါ (သို့) reset button ကို စက္ကန့် ၁၀ လောက်ဖိပြီး factory reset လုပ်ပါ"}, 404)
            rec = {"id": cid, "ip": ip,
                   "name": clean_text(data.get("name"), 40) or ip,
                   "room": clean_text(data.get("room"), 24),
                   "vendor": vendor, "quality": quality,
                   "user": "", "pass": "", "custom_url": found["url"], "path": "",
                   "http_snap": found["via"].startswith("http-")}
            rec["urls"] = build_urls(rec)
            put_cam(rec)
            add_event("cam", "anonymous %s via %s" % (ip, found["via"]))
            with REG_LOCK:
                ent = CAMS.get(cid)
            return self._json({"ok": True, "via": found["via"],
                               "cam": cam_public(ent["rec"], ent["worker"])})
        ok, left = auth_gate(cid, fresh=True)
        if not ok:
            return self._json({"ok": False, "wait": left,
                               "error": "စမ်းပြီး မှားနေပြီ — %d စက္ကန့်စောင့်ပြီးမှ ပြန်စမ်းပါ (မဟုတ်ရင် camera က account lock လုပ်လိမ့်မယ်)" % left}, 429)
        custom_url = str(data.get("url") or "").strip()
        path = str(data.get("path") or "").strip()[:200]
        if custom_url:
            allowed, why = camera_url_allowed(custom_url)
            if not allowed:
                return self._json({"ok": False, "error": why}, 400)
        rec = {
            "id": cid, "ip": ip,
            "name": clean_text(data.get("name"), 40) or ip,
            "room": clean_text(data.get("room"), 24),
            "vendor": clean_text(data.get("vendor"), 30),
            "quality": "sub" if data.get("quality") == "sub" else "main",
            "user": str(data.get("user") or "")[:64],
            "pass": str(data.get("pass") or "")[:128],
            "custom_url": custom_url,
            "path": path if path.startswith("/") or not path else "/" + path,
        }
        rec["urls"] = build_urls(rec)
        put_cam(rec)
        add_event("cam", "added %s (%s)" % (ip, rec["vendor"] or "generic"))
        with REG_LOCK:
            ent = CAMS.get(cid)
        return self._json({"ok": True, "cam": cam_public(ent["rec"], ent["worker"]),
                           "trying": len(rec["urls"])})

    def _handle_reconnect(self, cid):
        data = self._read_json() or {}
        with REG_LOCK:
            ent = CAMS.get(cid)
            rec = ent["rec"] if ent else None
        if not rec:
            return self._json({"ok": False, "error": "camera မတွေ့ပါ"}, 404)
        fresh = ("user" in data) or ("pass" in data)
        ok, left = auth_gate(cid, fresh=fresh)
        if not ok:
            return self._json({"ok": False, "wait": left,
                               "error": "ခဏစောင့်ပါ — %d စက္ကန့်အကြာမှ ပြန်စမ်းလို့ရမယ်" % left}, 429)
        if fresh:
            if "user" in data:
                rec["user"] = str(data.get("user") or "")[:64]
            if "pass" in data:
                rec["pass"] = str(data.get("pass") or "")[:128]
            rec["urls"] = build_urls(rec)
        put_cam(rec)
        add_event("cam", "reconnect %s" % cid)
        with REG_LOCK:
            ent = CAMS.get(cid)
        return self._json({"ok": True, "cam": cam_public(ent["rec"], ent["worker"])})

    # -- MJPEG stream ------------------------------------------------------
    def _stream(self, cid):
        with REG_LOCK:
            ent = CAMS.get(cid)
        if not ent:
            return self._send(404, "no camera", "text/plain")
        cam = ent["worker"]
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        last_seq = -1
        last_write = 0.0
        started = time.time()
        try:
            while True:
                with REG_LOCK:
                    cur = CAMS.get(cid)
                    if not cur or cur["worker"] is not cam:
                        break
                jpeg, seq, _ = cam.snapshot()
                now = time.time()
                if jpeg and (seq != last_seq or now - last_write > 5):
                    part = (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                    self.wfile.write(part)
                    self.wfile.flush()
                    last_seq = seq
                    last_write = now
                elif not jpeg and now - started > 60:
                    break
                time.sleep(0.03)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


LOGIN_FAILS = {}


# --------------------------------------------------------------------------
# Server: TLS handshake happens in the worker thread, never in accept loop
# --------------------------------------------------------------------------
class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, addr, handler, ssl_ctx=None):
        self.ssl_ctx = ssl_ctx
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        threading.Thread(target=self._process_request, args=(request, client_address),
                         daemon=True).start()

    def _process_request(self, request, client_address):
        if self.ssl_ctx is not None:
            try:
                request.settimeout(15)
                request = self.ssl_ctx.wrap_socket(request, server_side=True)
                request.settimeout(None)
            except (ssl.SSLError, OSError):
                try:
                    request.close()
                except OSError:
                    pass
                return
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, TimeoutError, ssl.SSLError)):
            return
        super().handle_error(request, client_address)


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def selftest():
    global SECRET_KEY
    SECRET_KEY = os.urandom(32)
    ok = True

    def check(name, cond):
        nonlocal ok
        print("  %s %s" % ("PASS" if cond else "FAIL", name))
        ok = ok and bool(cond)

    blob = seal("rtsp://admin:hunter2@192.168.1.64:554/x")
    check("seal hides secret", blob.startswith("enc1:") and "hunter2" not in blob)
    check("unseal roundtrip", unseal(blob) == "rtsp://admin:hunter2@192.168.1.64:554/x")
    check("unseal rejects tamper", unseal(blob[:-4] + "AAAA") == "")
    check("unseal legacy plaintext", unseal("rtsp://x") == "rtsp://x")
    check("mask_url hides password", mask_url("rtsp://admin:pw@10.0.0.2/x") == "rtsp://admin:***@10.0.0.2/x")
    check("url guard: lan ok", camera_url_allowed("rtsp://192.168.1.64:554/")[0])
    check("url guard: public blocked", not camera_url_allowed("http://example.com/")[0])
    check("url guard: metadata blocked", not camera_url_allowed("http://169.254.169.254/latest")[0])
    check("url guard: file blocked", not camera_url_allowed("file:///etc/passwd")[0])
    check("session roundtrip", check_session(make_session()))
    check("session rejects junk", not check_session("v1.9999999999.deadbeef"))
    urls = rtsp_candidates("192.168.1.64", "admin", "pw", "Dahua", "main")
    check("dahua path first", "/cam/realmonitor?channel=1&subtype=0" in urls[0])
    urls = rtsp_candidates("192.168.1.64", "admin", "pw", "Hikvision", "sub")
    check("hikvision sub path first", urls[0].endswith("/Streaming/Channels/102"))
    check("candidate creds quoted", "admin:pw@" in urls[0])
    jpg = b"\xff\xd8\xff\xc0\x00\x11\x08\x01\xe0\x02\x80\x03\x01\x22\x00" + b"\x00" * 10
    check("jpeg_size", jpeg_size(jpg) == (640, 480))
    kind, score, _ = classify([80, 554, 37777], "Dahua", "webs", "DVR", "", {"status": 200, "server": "Dahua"})
    check("classify camera", kind == "camera" and score >= 6)
    kind, _, _ = classify([80], "TP-Link", "lighttpd", "TL-WR841N Router", "", None)
    check("classify router", kind == "router")
    check("auth_kind 401", auth_kind("method DESCRIBE failed: 401 Unauthorized") == "401")
    check("auth_kind net", auth_kind("Connection refused") == "net")
    print("selftest:", "OK" if ok else "FAILED")
    return 0 if ok else 1


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    global DATA_DIR, SECRET_KEY, ADMIN_PASS, TLS_ON, FFMPEG
    ap = argparse.ArgumentParser(description="MHT Cam — LAN camera discovery + live viewer")
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--http", action="store_true", help="serve plain HTTP instead of HTTPS")
    ap.add_argument("--password", default=None, help="admin password (default: generated, data/admin.pass)")
    ap.add_argument("--subnet", default=None, help="subnet to scan, e.g. 192.168.1.0/24")
    ap.add_argument("--data-dir", default=None, help="where certs / cams.json live (default: ./data)")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.version:
        print("mhtcam", VERSION)
        return 0
    if args.selftest:
        return selftest()

    DATA_DIR = args.data_dir or os.environ.get("MHTCAM_DATA") or DATA_DIR
    os.makedirs(DATA_DIR, exist_ok=True)
    SECRET_KEY = load_secret()
    ADMIN_PASS = args.password or load_admin_pass()
    FFMPEG = shutil.which("ffmpeg")

    subnet_arg = args.subnet or os.environ.get("MHTCAM_SUBNET") or ""
    SCAN["subnet_arg"] = subnet_arg
    net, err = resolve_target(subnet_arg)
    if net:
        SCAN["subnet"] = str(net)
    else:
        SCAN["subnet_error"] = err

    ip = local_ip()
    TLS_ON = not args.http
    ctx = None
    if TLS_ON:
        try:
            cert, key = ensure_cert([ip, "127.0.0.1"])
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(certfile=cert, keyfile=key)
        except Exception as e:
            print("[!] HTTPS မရလို့ HTTP နဲ့ ဆက်လုပ်မယ်: %s" % e)
            TLS_ON = False
            ctx = None
    httpd = Server((args.bind, args.port), Handler, ssl_ctx=ctx)
    load_registry(start=True)
    threading.Thread(target=_boot_scan, args=(subnet_arg,), daemon=True).start()

    scheme = "https" if TLS_ON else "http"
    print("=" * 64)
    print("  MHT Cam %s — LAN camera discovery + live viewer" % VERSION)
    print("=" * 64)
    print("  URL        : %s://%s:%d/" % (scheme, ip, args.port))
    print("  Local      : %s://127.0.0.1:%d/" % (scheme, args.port))
    print("  Password   : %s" % ADMIN_PASS)
    print("  Subnet     : %s" % (SCAN["subnet"] or ("⚠ " + err)))
    print("  ffmpeg     : %s" % (("✓ " + FFMPEG) if FFMPEG else "✗ မတွေ့ပါ — brew install ffmpeg"))
    print("  Data       : %s" % DATA_DIR)
    print("  Cameras    : %d saved" % len(CAMS))
    print("=" * 64)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_all()
        print("\n[+] stopped")
    return 0


def _boot_scan(subnet_arg):
    """Warm the scan result shortly after boot so the UI has something to show."""
    time.sleep(0.5)
    if SCAN.get("subnet_error"):
        return
    try:
        start_scan()
    except Exception:
        pass


# --------------------------------------------------------------------------
# Embedded UI
# --------------------------------------------------------------------------
LOGIN_HTML = r"""<!DOCTYPE html>
<html lang="my"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MHT Cam — Login</title>
<style>
:root{--bg:#080c13;--panel:#111827;--line:#1f2a3a;--ink:#e7eef8;--muted:#8593a8;--accent:#2dd4bf;--bad:#f87171}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:radial-gradient(1200px 600px at 20% -10%,#12303a 0%,var(--bg) 60%);color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans Myanmar","Padauk",sans-serif;padding:24px}
.card{width:100%;max-width:380px;background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:32px 28px 26px;box-shadow:0 30px 80px rgba(0,0,0,.45)}
.logo{width:52px;height:52px;border-radius:14px;background:linear-gradient(135deg,#2dd4bf,#0ea5e9);display:flex;align-items:center;justify-content:center;margin-bottom:18px}
h1{margin:0 0 4px;font-size:22px;letter-spacing:.2px}
.sub{margin:0 0 22px;color:var(--muted);font-size:13px}
input{width:100%;background:#0b1220;border:1px solid var(--line);color:var(--ink);border-radius:11px;padding:13px 14px;font-size:15px;outline:none;margin-bottom:12px}
input:focus{border-color:var(--accent)}
button{width:100%;border:0;border-radius:11px;padding:13px;font-size:15px;font-weight:700;color:#04201c;background:linear-gradient(135deg,#2dd4bf,#22c3e6);cursor:pointer}
button:disabled{opacity:.5}
.err{color:#fca5a5;font-size:13px;min-height:20px;margin-top:10px}
</style></head>
<body>
<form class="card" id="f" autocomplete="off">
  <div class="logo"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#04201c" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg></div>
  <h1>MHT Cam</h1>
  <p class="sub">WiFi CCTV Viewer · ကိုယ်ပိုင် network ပေါ်က camera များ</p>
  <input id="pw" type="password" placeholder="Admin password" autocomplete="current-password" autofocus>
  <button id="go" type="submit">ဝင်မယ်</button>
  <div id="err" class="err"></div>
</form>
<script>
var f=document.getElementById('f'),pw=document.getElementById('pw'),err=document.getElementById('err'),go=document.getElementById('go');
f.addEventListener('submit',async function(e){e.preventDefault();err.textContent='';go.disabled=true;
try{var r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json','X-Mhtcam':'1'},body:JSON.stringify({password:pw.value})});
var d=await r.json().catch(function(){return{};});
if(r.ok&&d.ok){location.href='/';return;}
err.textContent=d.error||'Password မှားနေတယ်';}catch(x){err.textContent='server နဲ့ မချိတ်နိုင်ပါ';}
go.disabled=false;pw.select();});
</script>
</body></html>
"""

APP_HTML = r"""<!DOCTYPE html>
<html lang="my"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MHT Cam</title>
<style>
:root{--bg:#080c13;--panel:#0f1623;--panel2:#121b2b;--line:#1d2839;--line2:#27364c;--ink:#e7eef8;--muted:#8291a7;--accent:#2dd4bf;--accent2:#38bdf8;--ok:#34d399;--warn:#fbbf24;--bad:#f87171;--r:14px}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans Myanmar","Padauk",sans-serif;overflow:hidden}
button{font:inherit}
.btn{background:#18233a;border:1px solid var(--line2);color:var(--ink);border-radius:10px;padding:8px 13px;cursor:pointer;font-weight:600;font-size:13px;white-space:nowrap}
.btn:hover{background:#1f2d49}
.btn.primary{background:linear-gradient(135deg,#2dd4bf,#22c3e6);border-color:transparent;color:#04201c}
.btn.primary:hover{filter:brightness(1.08)}
.btn.ghost{background:transparent}
.btn.danger{background:#3a1717;border-color:#6b2b2b;color:#fca5a5}
.btn.mini{padding:5px 9px;font-size:12px;border-radius:8px}
.btn:disabled{opacity:.45;cursor:default}
.top{height:60px;display:flex;align-items:center;gap:12px;padding:0 16px;border-bottom:1px solid var(--line);background:rgba(10,15,24,.9);backdrop-filter:blur(8px)}
.brand{display:flex;align-items:center;gap:10px;margin-right:6px}
.brand .mk{width:32px;height:32px;border-radius:9px;background:linear-gradient(135deg,#2dd4bf,#0ea5e9);display:flex;align-items:center;justify-content:center}
.brand b{font-size:15px;letter-spacing:.2px;display:block;line-height:1.15}
.brand span{font-size:11px;color:var(--muted);display:block}
.pills{display:flex;gap:6px;margin-left:auto;align-items:center;flex-wrap:wrap;justify-content:flex-end}
.pill{font-size:11.5px;color:var(--muted);border:1px solid var(--line);border-radius:99px;padding:4px 10px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;white-space:nowrap}
.pill.ok{color:#6ee7b7;border-color:#1f4d3d}
.pill.bad{color:#fca5a5;border-color:#5b2626}
.body{display:flex;height:calc(100% - 60px)}
.side{width:236px;flex:0 0 236px;border-right:1px solid var(--line);background:var(--panel);display:flex;flex-direction:column;overflow:hidden}
.side-h{padding:13px 14px 9px;font-size:11px;text-transform:uppercase;letter-spacing:.12em;color:var(--muted);display:flex;justify-content:space-between}
#camList{flex:1;overflow:auto;padding:0 8px 12px}
.side-empty{color:var(--muted);font-size:12.5px;padding:10px 8px}
.sitem{display:flex;align-items:center;gap:9px;padding:8px 9px;border-radius:10px;cursor:pointer;margin-bottom:2px}
.sitem:hover{background:var(--panel2)}
.sitem .dot{width:8px;height:8px;border-radius:50%;background:#44546b;flex:0 0 8px}
.sitem.on .dot{background:var(--ok);box-shadow:0 0 8px rgba(52,211,153,.7)}
.sitem .sinfo{min-width:0;flex:1}
.sitem b{display:block;font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sitem span.sub{display:block;font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sitem .sst{font-size:10px;color:var(--muted);font-family:ui-monospace,monospace;text-transform:uppercase}
.sitem.on .sst{color:var(--ok)}
.main{flex:1;overflow:auto;padding:16px;position:relative}
.empty{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:10px;color:var(--muted)}
.empty h2{color:var(--ink);margin:0;font-size:20px}
.empty p{margin:0;max-width:420px}
.wall{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:12px}
.tile{position:relative;aspect-ratio:16/9;background:#05080e;border:1px solid var(--line);border-radius:var(--r);overflow:hidden;cursor:pointer;transition:border-color .15s,transform .15s}
.tile:hover{border-color:#2c4a5e}
.tile.live{border-color:#1d3b46}
.tile-img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000}
.tile-mask{position:absolute;inset:0;display:none;align-items:center;justify-content:center;background:rgba(5,8,14,.72);padding:14px;text-align:center}
.tile-state{font-size:12.5px;color:#cbd5e1}
.tile.dead .tile-state{color:#fca5a5}
.tile-top{position:absolute;top:0;left:0;right:0;display:flex;align-items:center;gap:7px;padding:9px 10px;background:linear-gradient(180deg,rgba(0,0,0,.72),transparent);pointer-events:none}
.tile-top .dot{width:8px;height:8px;border-radius:50%;background:#64748b;flex:0 0 8px}
.tile.live .tile-top .dot{background:var(--ok);box-shadow:0 0 8px rgba(52,211,153,.8)}
.tname{font-weight:700;font-size:13px;text-shadow:0 1px 2px #000;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.troom{font-size:11px;color:#cbd5e1;border:1px solid rgba(255,255,255,.18);border-radius:99px;padding:1px 7px;white-space:nowrap}
.tile-bot{position:absolute;left:0;right:0;bottom:0;display:flex;align-items:center;justify-content:space-between;padding:8px 9px;background:linear-gradient(0deg,rgba(0,0,0,.72),transparent)}
.tmeta{font-size:11px;color:#cbd5e1;font-family:ui-monospace,monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tacts{display:flex;gap:5px}
.tacts button{background:rgba(10,16,26,.75);border:1px solid rgba(255,255,255,.14);color:#e2e8f0;border-radius:8px;padding:4px 7px;cursor:pointer;font-size:13px;line-height:1}
.tacts button:hover{background:rgba(45,212,191,.25)}
/* focus */
.focus{position:fixed;inset:0;background:rgba(4,7,12,.94);z-index:40;display:flex;flex-direction:column}
.focus.hidden,.modal.hidden{display:none}
.f-top{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid var(--line)}
.f-top b{font-size:15px}
.f-sub{font-size:12px;color:var(--muted);font-family:ui-monospace,monospace}
.f-stage{flex:1;min-height:0;position:relative;background:#000;display:flex;align-items:center;justify-content:center}
.f-stage img{max-width:100%;max-height:100%;object-fit:contain}
.f-status{position:absolute;bottom:16px;left:50%;transform:translateX(-50%);background:rgba(58,23,23,.9);border:1px solid #6b2b2b;color:#fca5a5;padding:8px 14px;border-radius:10px;font-size:13px;display:none;max-width:90%}
.f-bot{display:flex;align-items:center;gap:8px;padding:10px 16px;border-top:1px solid var(--line);flex-wrap:wrap}
.f-bot .sp{flex:1}
.f-bot input{background:#0b1220;border:1px solid var(--line2);color:var(--ink);border-radius:9px;padding:7px 10px;font-size:13px;outline:none;width:130px}
.f-bot input:focus{border-color:var(--accent)}
.creds{display:none;gap:6px;align-items:center}
/* modals */
.modal{position:fixed;inset:0;background:rgba(4,7,12,.78);z-index:50;display:flex;align-items:center;justify-content:center;padding:18px}
.sheet{width:100%;max-width:760px;max-height:90vh;background:var(--panel);border:1px solid var(--line2);border-radius:18px;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 30px 90px rgba(0,0,0,.6)}
.sheet-h{display:flex;align-items:center;gap:10px;padding:16px 18px 12px;border-bottom:1px solid var(--line)}
.sheet-h b{font-size:16px}
.sheet-h .x{margin-left:auto}
.sheet-b{padding:14px 18px 18px;overflow:auto}
.bar{height:6px;border-radius:99px;background:#162033;overflow:hidden;margin:8px 0 6px}
.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,#2dd4bf,#38bdf8);transition:width .3s}
.stage{font-size:12.5px;color:var(--muted);font-family:ui-monospace,monospace}
.errline{color:#fca5a5;font-size:13px;margin-top:6px}
.srow{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-top:10px;background:var(--panel2)}
.srow-h{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.srow-h b{font-family:ui-monospace,monospace;font-size:13.5px}
.tag{font-size:10px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;border-radius:6px;padding:2px 6px;border:1px solid var(--line2);color:var(--muted)}
.tag.cam{background:rgba(45,212,191,.14);border-color:#1d5a56;color:#5eead4}
.tag.added{background:rgba(52,211,153,.14);border-color:#1f4d3d;color:#6ee7b7}
.smeta{font-size:11.5px;color:var(--muted);flex:1;min-width:120px}
.srow-c{display:flex;gap:6px;margin-top:9px;flex-wrap:wrap}
.srow-c input{background:#0b1220;border:1px solid var(--line2);color:var(--ink);border-radius:9px;padding:7px 9px;font-size:12.5px;outline:none;min-width:0}
.srow-c input:focus{border-color:var(--accent)}
.srow-c .u{width:92px}.srow-c .p{width:130px}.srow-c .n{flex:1;min-width:110px}
details.others{margin-top:12px}
details.others summary{cursor:pointer;color:var(--muted);font-size:12.5px;padding:4px 0}
.orow{font-size:12px;color:var(--muted);padding:3px 0}
.form{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.form label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)}
.form label.full{grid-column:1/-1}
.form input,.form select{background:#0b1220;border:1px solid var(--line2);color:var(--ink);border-radius:10px;padding:9px 10px;font-size:13.5px;outline:none;width:100%}
.form input:focus,.form select:focus{border-color:var(--accent)}
.form .actions{grid-column:1/-1;display:flex;gap:8px;justify-content:flex-end;margin-top:4px}
#toasts{position:fixed;right:16px;bottom:16px;z-index:80;display:flex;flex-direction:column;gap:8px}
.toast{background:#132033;border:1px solid #27405a;color:#dbeafe;padding:10px 14px;border-radius:11px;font-size:13px;box-shadow:0 12px 30px rgba(0,0,0,.5);max-width:340px}
.toast.bad{border-color:#6b2b2b;background:#2a1414;color:#fecaca}
@media (max-width:760px){.side{display:none}.form{grid-template-columns:1fr}}
</style></head>
<body>
<div class="top">
  <div class="brand">
    <div class="mk"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#04201c" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M23 7l-7 5 7 5V7z"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg></div>
    <div><b>MHT Cam</b><span>WiFi CCTV Viewer</span></div>
  </div>
  <div class="pills">
    <span class="pill" id="pillNet">subnet —</span>
    <span class="pill" id="pillFF">ffmpeg</span>
  </div>
  <button class="btn primary" id="btnScan">Scan WiFi</button>
  <button class="btn" id="btnAdd">+ Add</button>
  <button class="btn ghost" id="btnOut" title="Logout">⏻</button>
</div>

<div class="body">
  <aside class="side">
    <div class="side-h"><span>Cameras</span><span id="camCount"></span></div>
    <div id="camList"></div>
  </aside>
  <main class="main">
    <div id="empty" class="empty">
      <h2>Camera မရှိသေးပါ</h2>
      <p>WiFi ပေါ်က camera တွေကို ရှာဖို့ <b>Scan WiFi</b> ကို နှိပ်ပါ — ဒါမှမဟုတ် IP သိထားရင် <b>+ Add</b> နဲ့ ကိုယ်တိုင်ထည့်ပါ။</p>
      <button class="btn primary" id="btnScan2">Scan WiFi</button>
    </div>
    <div id="wall" class="wall" style="display:none"></div>
  </main>
</div>

<!-- focus view -->
<div id="focus" class="focus hidden">
  <div class="f-top">
    <b id="fTitle"></b><span class="f-sub" id="fSub"></span>
    <span style="flex:1"></span>
    <button class="btn mini" id="fSnap">📷 Snapshot</button>
    <button class="btn mini" id="fQ">SD သို့</button>
    <button class="btn mini" id="fFs">⛶ Fullscreen</button>
    <button class="btn mini" id="fRe">⟳ Reconnect</button>
    <button class="btn mini" id="fSave">💾 Save</button>
    <button class="btn mini danger" id="fDel">🗑</button>
    <button class="btn mini" id="fClose">✕</button>
  </div>
  <div class="f-stage" id="fStage">
    <img id="fImg" alt="">
    <div class="f-status" id="fStatus"></div>
  </div>
  <div class="f-bot">
    <input id="fName" placeholder="နာမည်" maxlength="40">
    <input id="fRoom" placeholder="အခန်း / နေရာ" maxlength="24">
    <span class="sp"></span>
    <div class="creds" id="fCreds">
      <input id="fUser" placeholder="user" autocomplete="off">
      <input id="fPass" type="password" placeholder="password" autocomplete="off">
      <button class="btn primary mini" id="fConnect">ချိတ်မယ်</button>
    </div>
  </div>
</div>

<!-- scan modal -->
<div id="scanModal" class="modal hidden">
  <div class="sheet">
    <div class="sheet-h"><b>WiFi Scan</b><span class="stage" id="scanStage"></span><button class="btn mini x" id="scanClose">✕</button></div>
    <div class="sheet-b">
      <div class="bar"><i id="scanBar"></i></div>
      <div class="errline" id="scanErr" style="display:none"></div>
      <div id="scanRes"></div>
    </div>
  </div>
</div>

<!-- add modal -->
<div id="addModal" class="modal hidden">
  <div class="sheet" style="max-width:520px">
    <div class="sheet-h"><b>Camera ထည့်မယ်</b><button class="btn mini x" id="addClose">✕</button></div>
    <div class="sheet-b">
      <form class="form" id="addForm" autocomplete="off">
        <label>IP address<input name="ip" placeholder="192.168.1.64" required></label>
        <label>Vendor<select name="vendor"><option value="">Auto / Generic</option><option>Hikvision</option><option>Dahua</option><option>XMeye</option><option>Axis</option><option>Reolink</option></select></label>
        <label>User<input name="user" placeholder="admin"></label>
        <label>Password<input name="pass" type="password" placeholder="password"></label>
        <label>နာမည်<input name="name" placeholder="Gate Cam"></label>
        <label>အခန်း / နေရာ<input name="room" placeholder="ရှေ့ခန်း"></label>
        <label>Quality<select name="quality"><option value="main">HD (main stream)</option><option value="sub">SD (sub stream)</option></select></label>
        <label>RTSP path (optional)<input name="path" placeholder="/Streaming/Channels/101"></label>
        <label class="full">သို့မဟုတ် URL အပြည့် (optional)<input name="url" placeholder="rtsp://user:pass@192.168.1.64:554/..."></label>
        <label class="full" style="flex-direction:row;align-items:center;gap:8px;color:var(--ink)"><input type="checkbox" name="anonymous" style="width:auto"> 🔓 လော့ဂ်အင် မလိုဘဲ စမ်းမယ် (password မလိုတဲ့ camera အတွက်)</label>
        <div class="actions"><button type="button" class="btn" id="addCancel">မလုပ်တော့</button><button type="submit" class="btn primary">ချိတ်မယ်</button></div>
      </form>
    </div>
  </div>
</div>

<div id="toasts"></div>

<script>
var S = {cams:[], tiles:{}, scan:null, scanSig:'', focus:null, scanTimer:null};
function $(s){ return document.querySelector(s); }
function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
function toast(msg, bad){
  var d = document.createElement('div'); d.className = 'toast' + (bad?' bad':''); d.textContent = msg;
  $('#toasts').appendChild(d); setTimeout(function(){ d.remove(); }, 4200);
}
async function api(path, opts){
  opts = opts || {};
  var headers = opts.headers || {};
  headers['X-Mhtcam'] = '1';
  var init = {method: opts.method || (opts.json ? 'POST' : 'GET'), headers: headers, cache:'no-store'};
  if (opts.json !== undefined){ headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.json); }
  var r = await fetch(path, init);
  if (r.status === 401){ location.href = '/login'; throw new Error('unauthorized'); }
  var d = await r.json().catch(function(){ return {}; });
  if (!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}

/* ---------- wall tiles ---------- */
function tileFor(c){
  var t = S.tiles[c.id];
  if (!t){
    t = document.createElement('div'); t.className = 'tile'; t.dataset.id = c.id;
    t.innerHTML = '<img class="tile-img" alt=""><div class="tile-mask"><span class="tile-state"></span></div>' +
      '<div class="tile-top"><i class="dot"></i><span class="tname"></span><span class="troom"></span></div>' +
      '<div class="tile-bot"><span class="tmeta"></span><span class="tacts">' +
      '<button data-act="snap" title="Snapshot">📷</button><button data-act="zoom" title="Expand">⤢</button></span></div>';
    var img = t.querySelector('.tile-img');
    img.addEventListener('error', function(){
      setTimeout(function(){ if (S.tiles[c.id] === t){ img.src = '/api/stream/' + encodeURIComponent(c.id) + '?t=' + Date.now(); } }, 2500);
    });
    t.addEventListener('click', function(e){
      var b = e.target.closest('button');
      if (b){
        e.stopPropagation();
        if (b.dataset.act === 'snap') window.open('/api/snapshot/' + encodeURIComponent(c.id) + '?dl=1', '_blank');
        else openFocus(c.id);
        return;
      }
      openFocus(c.id);
    });
    img.src = '/api/stream/' + encodeURIComponent(c.id) + '?t=' + Date.now();
    S.tiles[c.id] = t;
    $('#wall').appendChild(t);
  }
  t.querySelector('.tname').textContent = c.name || c.ip;
  var room = t.querySelector('.troom');
  room.textContent = c.room || ''; room.style.display = c.room ? '' : 'none';
  t.classList.toggle('live', !!c.online);
  t.classList.toggle('dead', c.state === 'auth' || c.state === 'error');
  var st = '';
  if (!c.online){
    if (c.state === 'auth') st = '🔒 ' + (c.error || 'auth required');
    else if (c.state === 'connecting') st = 'ချိတ်နေသည်…';
    else if (c.state === 'offline') st = 'offline — ပြန်ချိတ်နေသည်…';
    else if (c.state === 'live') st = 'stream ရပ်နေသည် — စောင့်နေသည်…';
    else st = c.error || 'stream မရပါ';
  }
  t.querySelector('.tile-state').textContent = st;
  t.querySelector('.tile-mask').style.display = c.online ? 'none' : 'flex';
  t.querySelector('.tmeta').textContent = c.online
    ? (c.fps ? c.fps + ' fps' : 'live') + (c.width ? ' · ' + c.width + '×' + c.height : '')
    : (c.vendor || c.ip);
  return t;
}

function renderSide(){
  var list = $('#camList'), cams = S.cams;
  $('#camCount').textContent = cams.length ? cams.length : '';
  if (!cams.length){ list.innerHTML = '<div class="side-empty">camera မရှိသေးပါ</div>'; return; }
  list.innerHTML = cams.map(function(c){
    var sst = c.online ? 'LIVE' : (c.state === 'auth' ? 'AUTH' : (c.state === 'connecting' ? '…' : 'OFF'));
    return '<div class="sitem' + (c.online ? ' on' : '') + '" data-id="' + esc(c.id) + '">' +
      '<i class="dot"></i><div class="sinfo"><b>' + esc(c.name || c.ip) + '</b><span class="sub">' +
      esc(c.room || c.vendor || c.ip) + '</span></div><span class="sst">' + sst + '</span></div>';
  }).join('');
  Array.prototype.forEach.call(list.querySelectorAll('.sitem'), function(el){
    el.addEventListener('click', function(){ openFocus(el.dataset.id); });
  });
}

/* ---------- polling ---------- */
async function poll(){
  try{
    var d = await api('/api/status');
    S.cams = d.cams || [];
    var net = $('#pillNet'); net.textContent = d.subnet || 'subnet —';
    net.classList.toggle('ok', !!d.subnet && !d.subnet_error);
    net.classList.toggle('bad', !!d.subnet_error);
    var ff = $('#pillFF'); ff.textContent = d.ffmpeg ? 'ffmpeg ✓' : 'ffmpeg ✗';
    ff.classList.toggle('ok', !!d.ffmpeg); ff.classList.toggle('bad', !d.ffmpeg);
    var ids = {};
    S.cams.forEach(function(c){ ids[c.id] = 1; });
    Object.keys(S.tiles).forEach(function(id){ if (!ids[id]){ S.tiles[id].remove(); delete S.tiles[id]; } });
    S.cams.forEach(tileFor);
    $('#empty').style.display = S.cams.length ? 'none' : 'flex';
    $('#wall').style.display = S.cams.length ? 'grid' : 'none';
    renderSide();
    if (S.focus) updateFocus();
  }catch(e){}
}

/* ---------- focus view ---------- */
function openFocus(id){
  var c = S.cams.filter(function(x){ return x.id === id; })[0];
  if (!c) return;
  S.focus = id;
  $('#focus').classList.remove('hidden');
  var img = $('#fImg');
  img.onerror = function(){
    setTimeout(function(){ if (S.focus === id) img.src = '/api/stream/' + encodeURIComponent(id) + '?t=' + Date.now(); }, 2500);
  };
  img.src = '/api/stream/' + encodeURIComponent(id) + '?t=' + Date.now();
  $('#fName').value = c.name || '';
  $('#fRoom').value = c.room || '';
  $('#fPass').value = '';
  updateFocus();
}
function closeFocus(){
  S.focus = null;
  $('#focus').classList.add('hidden');
  $('#fImg').removeAttribute('src');
}
function focusCam(){
  return S.cams.filter(function(x){ return x.id === S.focus; })[0] || null;
}
function updateFocus(){
  var c = focusCam();
  if (!c){ closeFocus(); return; }
  $('#fTitle').textContent = c.name || c.ip;
  $('#fSub').textContent = [c.ip, c.vendor, c.quality === 'sub' ? 'SD' : 'HD', c.online ? (c.fps + ' fps') : ''].filter(Boolean).join(' · ');
  var st = $('#fStatus');
  if (!c.online && (c.error || c.state !== 'connecting')){
    st.textContent = c.state === 'auth' ? '🔒 ' + c.error
      : (c.error || (c.state === 'live' ? 'stream ရပ်နေသည် — စောင့်နေသည်…' : 'stream မရပါ'));
    st.style.display = 'block';
  } else st.style.display = 'none';
  $('#fQ').textContent = c.quality === 'sub' ? 'HD သို့' : 'SD သို့';
  var needCreds = (c.state === 'auth' || c.state === 'error');
  $('#fCreds').style.display = needCreds ? 'flex' : 'none';
  var u = $('#fUser');
  if (needCreds && document.activeElement !== u && !u.value) u.value = c.user || 'admin';
}
$('#fClose').addEventListener('click', closeFocus);
$('#fSnap').addEventListener('click', function(){ if (S.focus) window.open('/api/snapshot/' + encodeURIComponent(S.focus) + '?dl=1', '_blank'); });
$('#fFs').addEventListener('click', function(){
  var el = $('#fStage');
  if (document.fullscreenElement) document.exitFullscreen(); else if (el.requestFullscreen) el.requestFullscreen();
});
$('#fQ').addEventListener('click', async function(){
  var c = focusCam(); if (!c) return;
  try{
    var d = await api('/api/cams/' + encodeURIComponent(c.id), {method:'PATCH', json:{quality: c.quality === 'sub' ? 'main' : 'sub'}});
    toast('Quality: ' + (d.cam.quality === 'sub' ? 'SD' : 'HD'));
    $('#fImg').src = '/api/stream/' + encodeURIComponent(c.id) + '?t=' + Date.now();
    poll();
  }catch(e){ toast(e.message, true); }
});
$('#fRe').addEventListener('click', async function(){
  var c = focusCam(); if (!c) return;
  try{ await api('/api/cams/' + encodeURIComponent(c.id) + '/reconnect', {method:'POST'}); toast('ပြန်ချိတ်နေသည်…'); $('#fImg').src = '/api/stream/' + encodeURIComponent(c.id) + '?t=' + Date.now(); poll(); }
  catch(e){ toast(e.message, true); }
});
$('#fConnect').addEventListener('click', async function(){
  var c = focusCam(); if (!c) return;
  try{
    await api('/api/cams/' + encodeURIComponent(c.id) + '/reconnect', {method:'POST', json:{user:$('#fUser').value.trim(), pass:$('#fPass').value}});
    toast('user/pass အသစ်နဲ့ ပြန်ချိတ်နေသည်…'); $('#fPass').value = '';
    $('#fImg').src = '/api/stream/' + encodeURIComponent(c.id) + '?t=' + Date.now(); poll();
  }catch(e){ toast(e.message, true); }
});
$('#fSave').addEventListener('click', async function(){
  var c = focusCam(); if (!c) return;
  try{
    var d = await api('/api/cams/' + encodeURIComponent(c.id), {method:'PATCH', json:{name:$('#fName').value.trim(), room:$('#fRoom').value.trim()}});
    toast('သိမ်းပြီးပါပြီ'); poll();
  }catch(e){ toast(e.message, true); }
});
$('#fDel').addEventListener('click', async function(){
  var c = focusCam(); if (!c) return;
  if (!confirm((c.name || c.ip) + ' ကို ဖျက်မလား?')) return;
  try{ await api('/api/cams/' + encodeURIComponent(c.id), {method:'DELETE'}); toast('ဖျက်ပြီးပါပြီ'); closeFocus(); poll(); }
  catch(e){ toast(e.message, true); }
});

/* ---------- scan modal ---------- */
function openScan(){ $('#scanModal').classList.remove('hidden'); refreshScan(); }
function closeScan(){ $('#scanModal').classList.add('hidden'); clearInterval(S.scanTimer); S.scanTimer = null; }
async function refreshScan(){
  try{
    var d = await api('/api/scan');
    renderScan(d.scan);
  }catch(e){}
  if (!S.scanTimer) S.scanTimer = setInterval(refreshScan, 1200);
}
async function startScan(){
  try{ await api('/api/scan', {method:'POST'}); S.scanSig = ''; openScan(); }
  catch(e){ toast(e.message, true); openScan(); }
}
function renderScan(s){
  S.scan = s;
  var running = !!s.running;
  $('#scanBar').style.width = (running ? s.progress : (s.error ? 0 : 100)) + '%';
  $('#scanStage').textContent = s.stage || '';
  var er = $('#scanErr');
  er.textContent = s.error || s.subnet_error || '';
  er.style.display = (s.error || s.subnet_error) ? 'block' : 'none';
  var found = s.found || [];
  var added = {}; S.cams.forEach(function(c){ added[c.id] = 1; });
  var sig = JSON.stringify(found.map(function(f){ return [f.ip, f.is_camera, f.vendor, f.title]; })) + '|' + (s.at || 0) + '|' + S.cams.length + '|' + running;
  if (sig === S.scanSig) return;
  S.scanSig = sig;
  var cams = found.filter(function(f){ return f.is_camera; });
  var others = found.filter(function(f){ return !f.is_camera; });
  var html = '';
  if (!found.length){
    html += '<div class="stage" style="padding:14px 0">' + (running ? 'ရှာဖွေနေသည်…' : 'device မတွေ့ပါ') + '</div>';
  }
  cams.forEach(function(c){
    var cid = 'cam-' + c.ip.replace(/[^0-9A-Za-z]+/g, '-');
    var meta = [c.vendor || 'unknown vendor', c.title, (c.notes || []).join(' · '), 'port ' + (c.ports || []).join(',')].filter(Boolean).join(' · ');
    html += '<div class="srow" data-ip="' + esc(c.ip) + '" data-vendor="' + esc(c.vendor || '') + '">' +
      '<div class="srow-h"><b>' + esc(c.ip) + '</b><span class="tag cam">CAMERA</span><span class="smeta">' + esc(meta) + '</span></div>';
    if (added[cid]){
      html += '<div class="srow-c"><span class="tag added">ချိတ်ပြီး</span></div>';
    } else {
      html += '<div class="srow-c"><input class="u" value="admin" placeholder="user" autocomplete="off">' +
        '<input class="p" type="password" placeholder="password" autocomplete="off">' +
        '<input class="n" placeholder="နာမည် (optional)" autocomplete="off">' +
        '<button class="btn primary c" type="button">ချိတ်မယ်</button>' +
        '<button class="btn anon" type="button" title="camera က login မလိုဘဲ stream ဖွင့်ထားသလား စမ်းမယ်">🔓 လော့ဂ်အင် မလိုဘဲ စမ်း</button></div>';
    }
    html += '</div>';
  });
  if (others.length){
    html += '<details class="others"><summary>ကျန်တဲ့ device ' + others.length + ' ခု (router · ဖုန်း · computer …)</summary>' +
      others.map(function(o){
        return '<div class="orow"><b>' + esc(o.ip) + '</b> · ' + esc(o.kind) + (o.vendor ? ' · ' + esc(o.vendor) : '') +
          (o.title ? ' · ' + esc(o.title) : '') + (o.ports && o.ports.length ? ' · port ' + o.ports.join(',') : '') + '</div>';
      }).join('') + '</details>';
  }
  $('#scanRes').innerHTML = html;
  Array.prototype.forEach.call($('#scanRes').querySelectorAll('.c'), function(b){
    b.addEventListener('click', async function(){
      var row = b.closest('.srow');
      var ip = row.dataset.ip, vendor = row.dataset.vendor || '';
      var u = row.querySelector('.u').value.trim(), p = row.querySelector('.p').value, n = row.querySelector('.n').value.trim();
      b.disabled = true; b.textContent = 'ချိတ်နေသည်…';
      try{
        await api('/api/cams', {json:{ip:ip, user:u, pass:p, name:n, vendor:vendor, quality:'main'}});
        toast('● ' + ip + ' ကို ချိတ်နေသည် — stream ရလာရင် tile ပေါ်လာမယ်');
        S.scanSig = ''; await poll(); refreshScan();
      }catch(e){
        toast('မချိတ်နိုင်ပါ: ' + e.message, true);
        b.disabled = false; b.textContent = 'ချိတ်မယ်';
      }
    });
  });
  Array.prototype.forEach.call($('#scanRes').querySelectorAll('.anon'), function(b){
    b.addEventListener('click', async function(){
      var row = b.closest('.srow');
      var ip = row.dataset.ip, vendor = row.dataset.vendor || '';
      var n = row.querySelector('.n').value.trim();
      var old = b.textContent;
      b.disabled = true; b.textContent = 'စမ်းနေသည်…';
      try{
        var d = await api('/api/cams', {json:{ip:ip, vendor:vendor, name:n, anonymous:true}});
        toast('🔓 ' + ip + ' — ' + (d.via || 'open') + ' stream တွေ့တယ် — tile ပေါ်လာမယ်');
        S.scanSig = ''; await poll(); refreshScan();
      }catch(e){
        toast(e.message, true);
        b.disabled = false; b.textContent = old;
      }
    });
  });
}
$('#btnScan').addEventListener('click', startScan);
$('#btnScan2').addEventListener('click', startScan);
$('#scanClose').addEventListener('click', closeScan);

/* ---------- add modal ---------- */
$('#btnAdd').addEventListener('click', function(){ $('#addModal').classList.remove('hidden'); });
function closeAdd(){ $('#addModal').classList.add('hidden'); }
$('#addClose').addEventListener('click', closeAdd);
$('#addCancel').addEventListener('click', closeAdd);
$('#addForm').addEventListener('submit', async function(e){
  e.preventDefault();
  var f = e.target, data = {};
  Array.prototype.forEach.call(f.elements, function(el){ if (el.name && el.type !== 'checkbox') data[el.name] = el.value.trim(); });
  var anon = f.querySelector('[name=anonymous]').checked;
  var btn = f.querySelector('button[type=submit]');
  btn.disabled = true;
  try{
    if (anon){
      var d = await api('/api/cams', {json:{ip:data.ip, vendor:data.vendor, name:data.name, room:data.room, anonymous:true}});
      toast('🔓 ' + data.ip + ' — ' + (d.via || 'open') + ' stream တွေ့တယ်');
    } else {
      await api('/api/cams', {json: data});
      toast('● ' + data.ip + ' ကို ချိတ်နေသည်');
    }
    f.reset(); closeAdd(); poll();
  }catch(err){ toast(err.message, true); }
  btn.disabled = false;
});

$('#btnOut').addEventListener('click', async function(){
  try{ await api('/api/logout', {method:'POST'}); }catch(e){}
  location.href = '/login';
});

document.addEventListener('keydown', function(e){ if (e.key === 'Escape'){ if (S.focus) closeFocus(); else { closeScan(); closeAdd(); } } });
setInterval(poll, 2000);
poll();
</script>
</body></html>
"""


if __name__ == "__main__":
    sys.exit(main())
