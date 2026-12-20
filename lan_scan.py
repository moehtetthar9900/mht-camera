#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lan_scan.py — "WiFi ပေါ်မှာ ဘာတွေရှိလဲ" ကို MacBook (သို့ Linux) ကနေ စစ်ပေးတဲ့ tool
================================================================================

လုပ်ပေးတာ
  - ကိုယ့် WiFi subnet ကို ping sweep → ARP table ကနေ IP + MAC ယူ
  - device တစ်ခုချင်းစီရဲ့ ဖွင့်ထားတဲ့ port တွေကို စစ် (RTSP / ONVIF / HTTP / printer …)
  - IP camera (Hikvision, Dahua, XMEye …) ဆိုရင် RTSP OPTIONS နဲ့ အတည်ပြု + ONVIF WS-Discovery
  - HTTP device တွေရဲ့ page title / Server header ယူ
  - ရလဒ်ကို ဇယားနဲ့ ပြ + `--json` နဲ့ ဖိုင်သိမ်း

သတိထားရမယ့်အချက်
  ဒီ tool က **network ပေါ်မှာ ရှိတဲ့ device တွေကို ရှာတွေ့တာ** ပါ။
  ဖုန်း (Android/iPhone) တွေရဲ့ camera ကို လှမ်းဖွင့်တာ မဟုတ်ဘူး — အဲ့ဒါ မဖြစ်နိုင်ပါဘူး။
  Camera ဆိုတာ **သူ့ဘက်က stream ပေးထားတဲ့** device (IP camera / CCTV / phone ပေါ်
  IP Webcam လို app run နေတဲ့အခါ) ကိုပဲ ရှာတွေ့နိုင်တယ်။

သုံးပုံ (macOS)
    python3 lan_scan.py                    # default WiFi subnet တစ်ခုလုံး
    python3 lan_scan.py --cidr 192.168.1.0/24
    python3 lan_scan.py --json devices.json
    python3 lan_scan.py --arp-only         # ping မလုပ်ဘဲ ARP table ပဲ ဖတ် (အမြန်)
    python3 lan_scan.py --ports 80,554,8000

Python 3 standard library ပဲ လိုတယ်။ root/sudo မလိုဘူး။
"""

import argparse
import concurrent.futures
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time

IS_MAC = sys.platform == "darwin"

# --------------------------------------------------------------------------
# Ports we care about  (port -> short label)
# --------------------------------------------------------------------------
PORT_LABELS = {
    21: "ftp", 22: "ssh", 23: "telnet", 80: "http", 139: "netbios", 443: "https",
    445: "smb", 502: "modbus", 548: "afp", 554: "rtsp", 631: "ipp", 1883: "mqtt",
    3389: "rdp", 5000: "upnp/airplay", 5900: "vnc", 7000: "airplay",
    8000: "hikvision", 8008: "chromecast", 8009: "chromecast", 8080: "http-alt",
    8081: "http-alt", 8443: "https-alt", 8554: "rtsp-alt", 8888: "http-alt",
    9000: "http-alt", 9100: "printer", 32400: "plex", 34567: "xmeye",
    37777: "dahua", 49152: "upnp", 62078: "iphone-sync",
}
DEFAULT_PORTS = sorted(PORT_LABELS)

# --------------------------------------------------------------------------
# Small OUI (MAC prefix) table — only well-known vendors, kept short on purpose
# --------------------------------------------------------------------------
OUI = {
    "00:1B:63": "Apple", "00:1E:C2": "Apple", "00:23:DF": "Apple", "3C:07:54": "Apple",
    "A4:5E:60": "Apple", "F0:18:98": "Apple", "8C:85:90": "Apple", "DC:2B:2A": "Apple",
    "78:7B:8A": "Apple", "F4:F1:5A": "Apple", "04:F1:3E": "Apple", "A8:66:7F": "Apple",
    "64:09:80": "Xiaomi", "78:11:DC": "Xiaomi", "28:6C:07": "Xiaomi", "F8:A4:5F": "Xiaomi",
    "50:8F:4C": "Xiaomi", "8C:BE:BE": "Xiaomi", "64:CC:2E": "Xiaomi",
    "8C:77:12": "Samsung", "5C:0A:5B": "Samsung", "3C:5A:B4": "Samsung", "E8:50:8B": "Samsung",
    "00:9E:C8": "Xiaomi", "0C:1D:AF": "Xiaomi",
    "00:1A:11": "Google", "F4:F5:D8": "Google", "54:60:09": "Google", "1C:F2:9A": "Google",
    "B8:27:EB": "Raspberry Pi", "DC:A6:32": "Raspberry Pi", "E4:5F:01": "Raspberry Pi",
    "24:0A:C4": "Espressif (IoT)", "30:AE:A4": "Espressif (IoT)", "84:F3:EB": "Espressif (IoT)",
    "50:02:91": "Espressif (IoT)", "A4:CF:12": "Espressif (IoT)",
    "00:1D:7E": "Cisco-Linksys", "C0:56:27": "Belkin", "B0:4E:26": "TP-Link",
    "50:C7:BF": "TP-Link", "A4:2B:B0": "TP-Link", "EC:08:6B": "TP-Link",
    "04:D9:F5": "ASUS", "2C:56:DC": "ASUS", "1C:87:2C": "ASUS",
    "A0:40:A0": "Netgear", "20:E5:2A": "Netgear", "C0:3F:0E": "Netgear",
    "00:1E:58": "D-Link", "C8:BE:19": "D-Link",
    "44:19:B6": "Hikvision", "C0:56:E3": "Hikvision", "BC:AD:28": "Hikvision",
    "4C:BD:8F": "Hikvision", "54:C4:15": "Hikvision",
    "3C:EF:8C": "Dahua", "90:02:A9": "Dahua", "E0:50:8B": "Dahua",
    "8C:E7:48": "Dahua", "38:AF:29": "Dahua",
    "00:80:F0": "Panasonic", "AC:84:C6": "TP-Link", "48:8F:5A": "Routerboard",
    "18:B4:30": "Nest", "44:65:0D": "Amazon", "68:54:FD": "Amazon",
    "B4:79:A7": "Sonos", "5C:AA:FD": "Sonos", "94:9F:3E": "Sonos",
    "B8:8A:EC": "HP", "3C:D9:2B": "HP", "00:17:A4": "HP",
    "00:1B:A9": "Brother", "00:1E:8F": "Canon", "44:D2:44": "Canon",
    "00:00:48": "Epson", "A4:5D:36": "Epson",
    "F0:79:59": "ASUS", "D8:50:E6": "ASUS", "70:8B:CD": "ASUS",
    "00:1C:42": "Parallels VM", "08:00:27": "VirtualBox VM", "00:50:56": "VMware VM",
    "52:54:00": "QEMU VM", "00:0C:29": "VMware VM",
}

# --------------------------------------------------------------------------
# Network discovery helpers
# --------------------------------------------------------------------------
def _run(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=timeout, text=True)
        return p.stdout or ""
    except Exception:
        return ""


def default_iface():
    """Interface that carries the default route (en0 on Mac WiFi)."""
    out = _run(["route", "-n", "get", "default"])
    m = re.search(r"interface:\s*(\S+)", out)
    if m:
        return m.group(1)
    # Linux fallback
    out = _run(["sh", "-c", "ip route show default 2>/dev/null"])
    m = re.search(r"dev\s+(\S+)", out)
    return m.group(1) if m else None


def iface_ipv4(iface):
    """(ip, prefix_len) of an interface, parsed from ifconfig."""
    out = _run(["ifconfig", iface]) if iface else ""
    if not out:
        out = _run(["sh", "-c", "ip -4 addr show 2>/dev/null"])
    m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+).*?netmask\s+(0x[0-9a-fA-F]+|\d+\.\d+\.\d+\.\d+)",
                  out, re.S)
    if not m:
        return None, 24
    ip = m.group(1)
    mask = m.group(2)
    if mask.startswith("0x"):
        bits = bin(int(mask, 16)).count("1")
    else:
        bits = sum(bin(int(x)).count("1") for x in mask.split("."))
    return ip, bits


def subnet_hosts(ip, prefix):
    """All usable host IPs in the subnet (capped to /22 to stay sane)."""
    prefix = max(prefix, 22)
    n = 1 << (32 - prefix)
    base = struct.unpack(">I", socket.inet_aton(ip))[0] & (~(n - 1) & 0xFFFFFFFF)
    first, last = base + 1, base + n - 1
    me = struct.unpack(">I", socket.inet_aton(ip))[0]
    out = []
    for v in range(first, last):
        if v != me:
            out.append(socket.inet_ntoa(struct.pack(">I", v)))
    return out


def ping(host, timeout_ms=900):
    ping_bin = "/sbin/ping" if os.path.exists("/sbin/ping") else "ping"
    if IS_MAC:
        cmd = [ping_bin, "-c", "1", "-n", "-W", str(timeout_ms), host]
    else:
        cmd = [ping_bin, "-c", "1", "-n", "-W", str(max(1, timeout_ms // 1000)), host]
    try:
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout_ms / 1000.0 + 1.5)
        return p.returncode == 0
    except Exception:
        return False


def ping_sweep(hosts, workers=64, timeout_ms=900):
    alive = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(ping, h, timeout_ms): h for h in hosts}
        for f in concurrent.futures.as_completed(futs):
            if f.result():
                alive.append(futs[f])
    return sorted(alive, key=lambda x: struct.unpack(">I", socket.inet_aton(x))[0])


def read_arp():
    """ip -> mac from the OS ARP cache (`arp -an`).

    macOS prints MACs without zero padding ("? (192.168.2.1) at 0:1b:63:4c:5d:6e
    on en0 ifscope [ethernet]"), Linux pads them to 17 chars — accept both and
    normalise so the vendor lookup still works.
    """
    arp_bin = "/usr/sbin/arp" if os.path.exists("/usr/sbin/arp") else "arp"
    out = _run([arp_bin, "-an"])
    table = {}
    for line in out.splitlines():
        m = re.search(r"\((\d+\.\d+\.\d+\.\d+)\)\s+at\s+([0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5})",
                      line)
        if m:
            mac = ":".join(p.zfill(2) for p in m.group(2).lower().split(":"))
            table[m.group(1)] = mac
    return table


def default_gateway():
    out = _run(["route", "-n", "get", "default"])
    m = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", out)
    if m:
        return m.group(1)
    out = _run(["sh", "-c", "ip route show default 2>/dev/null"])
    m = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", out)
    return m.group(1) if m else ""


def udp_arp_sweep(hosts, port=9, rounds=3, wait=0.35):
    """Populate the ARP cache with one UDP datagram per host, then read it.

    This finds live hosts even when ICMP is blocked or `ping` is not allowed to
    talk to the local network (macOS Local Network privacy), and needs no root.
    Sending in a few rounds avoids overflowing the kernel's ARP hold queue.
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
    except OSError:
        return {}
    try:
        for _ in range(max(1, rounds)):
            for h in hosts:
                try:
                    s.sendto(b"\x00", (h, port))
                except OSError:
                    pass
            time.sleep(wait)
    finally:
        try:
            s.close()
        except OSError:
            pass
    time.sleep(max(0.0, wait))
    return read_arp()


def tcp_sweep(hosts, ports=(554, 80, 8000, 34567), timeout=0.3, workers=128):
    """ip -> [open ports] with plain TCP connects (no ICMP, no root)."""
    found = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(scan_ports, h, list(ports), timeout): h for h in hosts}
        for f in concurrent.futures.as_completed(futs):
            try:
                open_ports = f.result()
            except Exception:
                open_ports = []
            if open_ports:
                found[futs[f]] = open_ports
    return found


def vendor_of(mac):
    return OUI.get(mac[:8].upper(), "")


def reverse_name(ip):
    try:
        socket.setdefaulttimeout(0.6)
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return ""


# --------------------------------------------------------------------------
# Port / service probes
# --------------------------------------------------------------------------
def tcp_open(ip, port, timeout=0.35):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    except Exception:
        return False
    finally:
        s.close()


def scan_ports(ip, ports, timeout=0.35):
    open_ports = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(32, len(ports) or 1)) as ex:
        futs = {ex.submit(tcp_open, ip, p, timeout): p for p in ports}
        for f in concurrent.futures.as_completed(futs):
            if f.result():
                open_ports.append(futs[f])
    return sorted(open_ports)


def http_banner(ip, port=80, timeout=1.2):
    """Return (server_header, title) from a plain HTTP GET."""
    try:
        s = socket.create_connection((ip, port), timeout=timeout)
        s.settimeout(timeout)
        req = ("GET / HTTP/1.0\r\nHost: %s\r\nUser-Agent: lan-scan/1.0\r\n\r\n" % ip).encode()
        s.sendall(req)
        buf = b""
        while len(buf) < 8192:
            try:
                chunk = s.recv(2048)
            except socket.timeout:
                break
            if not chunk:
                break
            buf += chunk
        s.close()
        text = buf.decode("utf-8", "replace")
        server = ""
        m = re.search(r"(?im)^server:\s*(.+?)\r?$", text)
        if m:
            server = m.group(1).strip()
        title = ""
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:60]
        return server, title
    except Exception:
        return "", ""


def rtsp_probe(ip, port=554, timeout=1.2):
    """RTSP OPTIONS -> Server header (confirms it really is a camera/streamer)."""
    try:
        s = socket.create_connection((ip, port), timeout=timeout)
        s.settimeout(timeout)
        msg = "OPTIONS rtsp://%s:%d/ RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: lan-scan\r\n\r\n" % (ip, port)
        s.sendall(msg.encode())
        data = s.recv(1024).decode("utf-8", "replace")
        s.close()
        if data.startswith("RTSP/"):
            m = re.search(r"(?im)^server:\s*(.+?)\r?$", data)
            return True, (m.group(1).strip() if m else "RTSP")
        return False, ""
    except Exception:
        return False, ""


def onvif_discover(timeout=2.0):
    """WS-Discovery multicast probe -> {ip: [xaddr, ...]}"""
    found = {}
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
        '</e:Body></e:Envelope>' % ("00000000-0000-4000-8000-%012d" % (int(time.time()) % 10 ** 12))
    ).encode()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.4)
        s.sendto(body, ("239.255.255.250", 3702))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = s.recvfrom(8192)
            except socket.timeout:
                continue
            txt = data.decode("utf-8", "replace")
            addrs = re.findall(r"<[^>]*XAddrs[^>]*>(.*?)</[^>]*XAddrs>", txt, re.S)
            if addrs:
                found.setdefault(addr[0], []).extend(
                    a for a in addrs[0].split() if a.startswith("http"))
        s.close()
    except Exception:
        pass
    return found


# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------
def classify(ports, vendor, server, title, rtsp_ok):
    """Strongest signal wins: camera > printer/TV > phone > computer > web UI."""
    notes, kind = [], "unknown"
    p = set(ports)

    # --- camera signals (highest confidence) ---
    if rtsp_ok or 554 in p or 8554 in p:
        kind = "IP camera"
        notes.append("RTSP stream")
    if 37777 in p:
        kind = "IP camera"
        notes.append("Dahua")
    if 34567 in p:
        kind = "IP camera"
        notes.append("XMEye / cheap CCTV")
    if 8000 in p and kind == "IP camera":
        notes.append("Hikvision-style")

    if kind == "unknown":
        if {9100, 631} & p:
            kind = "Printer"
        elif 8009 in p or 8008 in p:
            kind = "Chromecast / TV"
        elif 62078 in p or (vendor == "Apple" and 7000 in p):
            kind = "iPhone / iPad"
        elif 548 in p:
            kind = "Mac"
        elif {445, 139} & p:
            kind = "Computer"
        elif 22 in p:
            kind = "Computer / server"
        elif {80, 443, 8080, 8443} & p:
            low = (server + " " + title).lower()
            if any(k in low for k in ("router", "tp-link", "netgear", "asus", "d-link",
                                      "huawei", "zte", "openwrt", "gateway", "modem")):
                kind = "Router"
            elif any(k in low for k in ("camera", "nvr", "dvr", "hikvision", "dahua",
                                        "onvif", "webcam")):
                kind = "IP camera"
                notes.append("web UI looks like a camera")
            else:
                kind = "Web device"
    if kind == "unknown" and vendor:
        kind = vendor
    if not vendor and not notes:
        notes.append("MAC not in table")
    return kind, notes


def scan_host(ip, ports, timeout=0.35, deep=True):
    ports_open = scan_ports(ip, ports, timeout)
    info = {"ip": ip, "ports": ports_open, "name": "", "mac": "", "vendor": "",
            "kind": "unknown", "server": "", "title": "", "notes": []}
    if not ports_open:
        return info
    if deep:
        if 80 in ports_open:
            info["server"], info["title"] = http_banner(ip, 80)
        if 554 in ports_open:
            ok, srv = rtsp_probe(ip, 554)
            if ok:
                info["notes"].append("RTSP: " + srv)
        if not info["server"] and 8080 in ports_open:
            info["server"], info["title"] = http_banner(ip, 8080)
    return info


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="LAN device / camera scanner for macOS")
    ap.add_argument("--cidr", help="e.g. 192.168.1.0/24 (default: auto-detect from WiFi iface)")
    ap.add_argument("--iface", help="interface (default: default-route iface, e.g. en0)")
    ap.add_argument("--ports", help="comma separated ports (default: built-in list)")
    ap.add_argument("--timeout", type=float, default=0.35, help="TCP connect timeout (s)")
    ap.add_argument("--arp-only", action="store_true", help="skip ping sweep, use ARP cache only")
    ap.add_argument("--no-onvif", action="store_true", help="skip ONVIF WS-Discovery")
    ap.add_argument("--json", metavar="FILE", help="write result as JSON")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    ports = ([int(x) for x in args.ports.split(",") if x.strip()] if args.ports
             else DEFAULT_PORTS)

    iface = args.iface or default_iface()
    if args.cidr:
        ip, prefix = args.cidr.split("/")[0], int(args.cidr.split("/")[1])
    else:
        ip, prefix = iface_ipv4(iface)
        if not ip:
            print("WiFi interface/IP ရှာမရပါ — --cidr 192.168.x.0/24 နဲ့ ကိုယ်တိုင်ပေးပါ")
            return 2
        prefix = 24  # most home WiFi; safer than trusting a /16 mask

    if not args.quiet:
        print("interface : %s" % (iface or "?"))
        print("subnet    : %s/%d   (%d hosts)" % (ip, prefix, (1 << (32 - prefix)) - 2))
        print("my IP     : %s" % ip)

    hosts = subnet_hosts(ip, prefix)

    if args.arp_only:
        alive = []
    else:
        if not args.quiet:
            print("ping sweep …", end="", flush=True)
        t0 = time.time()
        alive = ping_sweep(hosts)
        if not args.quiet:
            print(" %d alive (%.1fs)" % (len(alive), time.time() - t0))

    arp = read_arp()
    candidates = set(alive) | set(arp.keys())
    candidates = {c for c in candidates if c.split(".")[:3] == ip.split(".")[:3]}

    # ONVIF cameras announce themselves even if ICMP is blocked
    onvif = {} if args.no_onvif else onvif_discover()
    candidates |= set(onvif.keys())

    if not args.quiet:
        print("port scan on %d device(s) …" % len(candidates))

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(scan_host, h, ports, args.timeout, True) for h in sorted(candidates)]
        for f in concurrent.futures.as_completed(futs):
            r = f.result()
            r["mac"] = arp.get(r["ip"], "")
            r["vendor"] = vendor_of(r["mac"]) if r["mac"] else ""
            r["name"] = reverse_name(r["ip"])
            if r["ip"] in onvif:
                r["notes"].append("ONVIF: " + onvif[r["ip"]][0])
            rtsp_ok = any(n.startswith("RTSP:") for n in r["notes"])
            kind, extra = classify(r["ports"], r["vendor"], r["server"], r["title"], rtsp_ok)
            r["kind"] = kind
            r["notes"] = extra + r["notes"]
            results.append(r)

    results.sort(key=lambda r: struct.unpack(">I", socket.inet_aton(r["ip"]))[0])

    # ---------------- print table ----------------
    if not args.quiet:
        print()
        hdr = "%-15s %-17s %-16s %-18s %s" % ("IP", "MAC", "VENDOR", "KIND", "DETAIL")
        print(hdr)
        print("-" * len(hdr))
        for r in results:
            detail = []
            if r["ports"]:
                detail.append("ports " + ",".join(str(p) for p in r["ports"][:6]))
            if r["server"]:
                detail.append(r["server"][:24])
            if r["title"]:
                detail.append("“%s”" % r["title"][:26])
            if r["name"] and r["name"] != r["ip"]:
                detail.append(r["name"][:28])
            for n in r["notes"]:
                detail.append(n[:40])
            print("%-15s %-17s %-16s %-18s %s" % (
                r["ip"], r["mac"] or "-", r["vendor"] or "-", r["kind"],
                " | ".join(detail)))

        cams = [r for r in results if r["kind"] == "IP camera"]
        print()
        print("စုစုပေါင်း %d device · IP camera %d · router %d · phone/tablet %d" % (
            len(results), len(cams),
            sum(1 for r in results if r["kind"] == "Router"),
            sum(1 for r in results if "iPhone" in r["kind"])))
        if cams:
            print("\nCamera တွေရဲ့ stream URL စမ်းရန် (VLC ထဲထည့်ပါ):")
            for r in cams:
                print("  rtsp://%s:554/   ← %s %s" % (r["ip"], r["vendor"] or "", r["title"] or ""))
        print("\nမှတ်ချက် — ဖုန်းတွေရဲ့ camera ကို ဒီ scan နဲ့ မတွေ့နိုင်ပါ။")
        print("ဖုန်းက camera ပို့နေမှ (OwnCam page/app run နေမှ) သာ တွေ့နိုင်တယ်။")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"scanned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "subnet": "%s/%d" % (ip, prefix),
                       "devices": results}, f, ensure_ascii=False, indent=2)
        print("\nJSON → %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
