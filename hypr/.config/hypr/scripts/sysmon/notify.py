import json
import os
import subprocess


def send(notification):
    app, urgency, summary, body = notification
    try:
        subprocess.Popen(["notify-send", "-a", app, "-u", urgency, summary, body])
    except OSError:
        pass


class HermesWatcher:
    """Notifications for hermes-panel transitions. The first state seen, and the
    first after the web server comes back, is a baseline and never notifies."""

    def __init__(self):
        self.reachable = None
        self.down = set()
        self.failed = set()

    def observe(self, hermes):
        notes = []
        if hermes is None:
            if self.reachable:
                notes.append(("hermes-panel", "critical", "hermes-panel web server isn't answering", ""))
            self.reachable = False
            return notes

        down = {s["name"] for s in hermes["services"] if not s["active"]}
        failed = {j["key"]: j["title"] for j in hermes["jobs"] if j["state"] == "failed"}
        if self.reachable:
            for name in sorted(down - self.down):
                notes.append(("hermes-panel", "critical", f"hermes-panel: {name} is down", ""))
            for key in sorted(failed.keys() - self.failed):
                notes.append(("hermes-panel", "normal", "hermes-panel job failed", failed[key] or key))
        self.reachable = True
        self.down = down
        self.failed = set(failed)
        return notes


def gpu_event_notification(line):
    try:
        event = json.loads(line)
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    kind = event.get("kind")
    if kind == "reserved-changed":
        if event.get("reserved"):
            owners = ", ".join(event.get("owners") or []) or "unknown"
            return ("gpu-arbiter", "normal", "GPU reserved", f"by {owners}; models evicted")
        return ("gpu-arbiter", "low", "GPU released", "Models can load again")
    if kind == "lease-revoked" and event.get("tier") == "chat":
        return ("gpu-arbiter", "normal", f"{event.get('holder')} evicted from GPU",
                f"reason: {event.get('reason') or 'unknown'}")
    return None


class EventFollower:
    """Returns complete lines appended to a log since the last call, starting at
    its end when created, and starting over when the file is replaced or shrinks."""

    def __init__(self, path):
        self.path = path
        self.partial = b""
        try:
            st = os.stat(path)
            self.inode, self.offset = st.st_ino, st.st_size
        except OSError:
            self.inode, self.offset = None, 0

    def read_new(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        if st.st_ino != self.inode or st.st_size < self.offset:
            self.inode, self.offset, self.partial = st.st_ino, 0, b""
        if st.st_size == self.offset:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            data = f.read()
        self.offset += len(data)
        *lines, self.partial = (self.partial + data).split(b"\n")
        return [line.decode(errors="replace") for line in lines]
