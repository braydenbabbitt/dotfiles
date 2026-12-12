import glob
import http.client
import json
import os
import re
import socket
import subprocess

ARBITER = os.path.expanduser("~/.local/bin/gpu-arbiter")
HERMES_SOCKET = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "hermes-panel", "web.sock"
)


def read(path):
    with open(path) as f:
        return f.read()


def parse_cpu_times(text):
    """(total, idle) jiffies per line of /proc/stat: index 0 is the aggregate, then each core."""
    times = []
    for line in text.splitlines():
        if not line.startswith("cpu"):
            continue
        fields = [int(v) for v in line.split()[1:]]
        idle = fields[3] + fields[4]
        times.append((sum(fields[:8]), idle))
    return times


def cpu_usage(before, after):
    usage = []
    for (t0, i0), (t1, i1) in zip(before, after):
        total = t1 - t0
        usage.append(0.0 if total <= 0 else (total - (i1 - i0)) / total * 100)
    return usage


def parse_meminfo(text):
    kb = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        kb[key] = int(rest.split()[0])
    return {
        "mem_total": kb["MemTotal"] * 1024,
        "mem_used": (kb["MemTotal"] - kb["MemAvailable"]) * 1024,
        "swap_total": kb["SwapTotal"] * 1024,
        "swap_used": (kb["SwapTotal"] - kb["SwapFree"]) * 1024,
    }


def default_route_iface(text):
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) > 1 and fields[1] == "00000000":
            return fields[0]
    return None


def parse_net_dev(text):
    counters = {}
    for line in text.splitlines()[2:]:
        name, _, rest = line.partition(":")
        fields = rest.split()
        counters[name.strip()] = (int(fields[0]), int(fields[8]))
    return counters


def net_rates(before, after, iface, seconds):
    if iface not in before or iface not in after or seconds <= 0:
        return (0.0, 0.0)
    (rx0, tx0), (rx1, tx1) = before[iface], after[iface]
    return (max(rx1 - rx0, 0) / seconds, max(tx1 - tx0, 0) / seconds)


def parse_iw_link(text):
    rx = re.search(r"rx bitrate:\s*([\d.]+)", text)
    tx = re.search(r"tx bitrate:\s*([\d.]+)", text)
    if not rx or not tx:
        return None
    return (float(rx.group(1)), float(tx.group(1)))


def link_rate(iface):
    """{"kind": "wifi"|"wired", "rx": Mbit/s, "tx": Mbit/s}, or None when unknown."""
    if os.path.isdir(f"/sys/class/net/{iface}/wireless"):
        try:
            out = subprocess.run(["iw", "dev", iface, "link"], capture_output=True, text=True, timeout=2).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        rates = parse_iw_link(out)
        return rates and {"kind": "wifi", "rx": rates[0], "tx": rates[1]}
    try:
        speed = int(read(f"/sys/class/net/{iface}/speed"))
    except (OSError, ValueError):
        return None
    return {"kind": "wired", "rx": float(speed), "tx": float(speed)} if speed > 0 else None


def cpu_temperature(hwmon_root="/sys/class/hwmon"):
    wanted = {"k10temp": "Tctl", "coretemp": "Package id 0"}
    found = {}
    for hwmon in sorted(glob.glob(os.path.join(hwmon_root, "hwmon*"))):
        try:
            name = read(os.path.join(hwmon, "name")).strip()
        except OSError:
            continue
        if name not in wanted:
            continue
        for label_path in glob.glob(os.path.join(hwmon, "temp*_label")):
            try:
                if read(label_path).strip() == wanted[name]:
                    found[name] = int(read(label_path.replace("_label", "_input"))) / 1000
            except (OSError, ValueError):
                pass
    return found.get("k10temp", found.get("coretemp"))


def gpu_status():
    """The arbiter's status document, or None when the daemon can't be reached."""
    try:
        out = subprocess.run([ARBITER, "status", "--json"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except ValueError:
        return None


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("hp", timeout=timeout)
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


def hermes_request(method, path, timeout=2):
    conn = UnixHTTPConnection(HERMES_SOCKET, timeout)
    try:
        conn.request(method, path, headers={"Content-Length": "0"} if method == "POST" else {})
        resp = conn.getresponse()
        body = resp.read()
        if resp.status >= 400:
            raise OSError(f"{method} {path}: HTTP {resp.status}")
        return json.loads(body) if body else None
    finally:
        conn.close()


def hermes():
    """Services, Overview attention items and jobs, or None when the web server can't be reached."""
    try:
        snapshot = hermes_request("GET", "/api/snapshot") or {}
        jobs = hermes_request("GET", "/api/jobs") or []
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return {
        "services": [{"name": s["Name"], "active": s["Active"]} for s in snapshot.get("Services") or []],
        "attention": [{"level": a["level"], "text": a["text"]} for a in snapshot.get("Attention") or []],
        "jobs": [
            {k: j.get(k) for k in ("id", "key", "title", "state", "end", "retryable")}
            for j in jobs
        ],
    }
