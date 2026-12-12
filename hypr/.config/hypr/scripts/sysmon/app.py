import json
import os
import socket
import subprocess
import sys
import threading
import time

import bar
import collect
import notify
from history import History

RUNTIME_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "sysmon")
STATE_FILE = os.path.join(RUNTIME_DIR, "bar.json")
CONTROL_SOCKET = os.path.join(RUNTIME_DIR, "control.sock")
OPEN_FLAG = os.path.join(RUNTIME_DIR, "popup-open")
TAB_FILE = os.path.join(RUNTIME_DIR, "tab")
EVENTS = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "gpu-arbiter", "events.jsonl"
)

HISTORY_SECONDS = 120
HERMES_EVERY = 3
LINK_EVERY = 10


def monitor_at(x, y, monitors):
    for m in monitors:
        scale = m.get("scale") or 1
        width, height = m["width"] / scale, m["height"] / scale
        if m["x"] <= x < m["x"] + width and m["y"] <= y < m["y"] + height:
            return m["name"]
    return None


def hyprctl_json(*args):
    out = subprocess.run(["hyprctl", *args, "-j"], capture_output=True, text=True, timeout=2).stdout
    return json.loads(out)


def cursor_monitor():
    try:
        pos = hyprctl_json("cursorpos")
        return monitor_at(pos["x"], pos["y"], hyprctl_json("monitors"))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return None


def send_command(line):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(2)
        s.connect(CONTROL_SOCKET)
        s.sendall(line.encode() + b"\n")


def toggle(entry_point):
    line = f"toggle {cursor_monitor() or ''}".strip()
    try:
        send_command(line)
        return
    except OSError:
        pass
    subprocess.Popen([entry_point, "run"], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 10
    while time.time() < deadline:
        time.sleep(0.2)
        try:
            send_command(line)
            return
        except OSError:
            continue
    sys.exit("sysmon didn't start")


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def gib(n):
    return f"{n / 1073741824:.1f}"


def summary_tooltip(sample):
    parts = [f"CPU {sample['cpu'][0]:.0f}%"]
    if sample["temp"] is not None:
        parts.append(f"{sample['temp']:.0f}°C")
    mem = sample["mem"]
    parts.append(f"RAM {gib(mem['mem_used'])}/{gib(mem['mem_total'])}G")
    gpu = sample["gpu"]
    if gpu:
        parts.append(f"VRAM {gib(gpu['vram']['used_bytes'])}/{gib(gpu['vram']['total_bytes'])}G")
    return " · ".join(parts) + "\n<small>click for details</small>"


class Sampler(threading.Thread):
    """Samples every second on its own thread so a slow source never blocks the UI.
    on_sample is called from this thread with each new sample."""

    def __init__(self, on_sample):
        super().__init__(daemon=True)
        self.on_sample = on_sample
        self.history = {k: History(HISTORY_SECONDS) for k in ("cpu", "mem", "rx", "tx", "vram")}
        self.hermes_watcher = notify.HermesWatcher()
        self.events = notify.EventFollower(EVENTS)

    def run(self):
        cpu_before = collect.parse_cpu_times(collect.read("/proc/stat"))
        net_before = collect.parse_net_dev(collect.read("/proc/net/dev"))
        t_before = time.monotonic()
        hermes, link, iface = None, None, None
        tick = 0
        while True:
            time.sleep(1)
            now = time.monotonic()
            cpu_now = collect.parse_cpu_times(collect.read("/proc/stat"))
            net_now = collect.parse_net_dev(collect.read("/proc/net/dev"))
            new_iface = collect.default_route_iface(collect.read("/proc/net/route"))
            if new_iface != iface or tick % LINK_EVERY == 0:
                iface = new_iface
                link = collect.link_rate(iface) if iface else None
            rx, tx = collect.net_rates(net_before, net_now, iface, now - t_before) if iface else (0.0, 0.0)
            cpu = collect.cpu_usage(cpu_before, cpu_now)
            cpu_before, net_before, t_before = cpu_now, net_now, now

            if tick % HERMES_EVERY == 0:
                hermes = collect.hermes()
                for n in self.hermes_watcher.observe(hermes):
                    notify.send(n)
            for line in self.events.read_new():
                n = notify.gpu_event_notification(line)
                if n:
                    notify.send(n)

            mem = collect.parse_meminfo(collect.read("/proc/meminfo"))
            gpu = collect.gpu_status()
            self.history["cpu"].append(cpu[0])
            self.history["mem"].append(mem["mem_used"] / mem["mem_total"] * 100)
            self.history["rx"].append(rx)
            self.history["tx"].append(tx)
            if gpu:
                self.history["vram"].append(gpu["vram"]["used_bytes"] / gpu["vram"]["total_bytes"] * 100)

            sample = {
                "cpu": cpu,
                "temp": collect.cpu_temperature(),
                "mem": mem,
                "net": {"iface": iface, "rx": rx, "tx": tx, "link": link},
                "gpu": gpu,
                "hermes": hermes,
                "history": {k: h.values() for k, h in self.history.items()},
            }
            try:
                write_atomic(STATE_FILE, json.dumps(bar.bar_json(gpu, hermes, summary_tooltip(sample))))
            except OSError:
                pass
            self.on_sample(sample)
            tick += 1


class ControlServer(threading.Thread):
    """Accepts one-line commands (e.g. "toggle DP-2") on the control socket.
    on_command is called from this thread."""

    def __init__(self, on_command):
        super().__init__(daemon=True)
        self.on_command = on_command
        if os.path.exists(CONTROL_SOCKET):
            os.unlink(CONTROL_SOCKET)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(CONTROL_SOCKET)
        self.server.listen()

    def run(self):
        while True:
            conn, _ = self.server.accept()
            with conn:
                conn.settimeout(2)
                try:
                    line = conn.makefile().readline().strip()
                except OSError:
                    continue
            command, _, arg = line.partition(" ")
            if command:
                self.on_command(command, arg)


def already_running():
    try:
        send_command("ping")
        return True
    except OSError:
        return False


def set_open_flag(is_open):
    try:
        if is_open:
            open(OPEN_FLAG, "w").close()
        elif os.path.exists(OPEN_FLAG):
            os.unlink(OPEN_FLAG)
    except OSError:
        pass


def load_tab():
    try:
        return collect.read(TAB_FILE).strip()
    except OSError:
        return ""


def save_tab(name):
    try:
        write_atomic(TAB_FILE, name)
    except OSError:
        pass
