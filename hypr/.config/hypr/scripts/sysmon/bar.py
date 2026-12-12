import json
import os
import time

ICON = "\U000F0A07"
GREY = "#808080"
GREEN = "#7FFF00"
BLUE = "#00BFFF"
RED = "#FF4040"
DIM = "#555555"
STALE_SECONDS = 5


def gpu_state(gpu):
    """One of idle/chat/background/reserved/down, with the icon colour for it."""
    if gpu is None:
        return "down", DIM
    if gpu.get("reserved"):
        return "reserved", RED
    tiers = {lease.get("tier") for lease in gpu.get("leases") or []}
    if "chat" in tiers:
        return "chat", GREEN
    if tiers:
        return "background", BLUE
    return "idle", GREY


def bar_json(gpu, hermes, tooltip=""):
    _, colour = gpu_state(gpu)
    badges = []
    css = "ok"
    if hermes is not None:
        problems = sum(1 for a in hermes["attention"] if a["level"] == "bad")
        if problems:
            badges.append(f"<span color='{RED}'>⚠{problems}</span>")
            css = "problem"
        if any(j["state"] == "running" for j in hermes["jobs"]):
            badges.append("⠋")
            if css == "ok":
                css = "busy"
    text = f"<span color='{colour}'> {ICON} </span>" + (" ".join(badges) + " " if badges else "")
    return {"text": text, "tooltip": tooltip, "class": css}


def down_json():
    return {
        "text": f"<span color='{DIM}'> {ICON} </span>",
        "tooltip": "sysmon isn't running. Click to start it.",
        "class": "down",
    }


def bar_from_state_file(path, now=None):
    now = time.time() if now is None else now
    try:
        if now - os.stat(path).st_mtime > STALE_SECONDS:
            return down_json()
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return down_json()
