"""Smart share: Ambient renders give way to other work on the PC.

- every ffmpeg runs at BELOW_NORMAL priority (other apps get the CPU first, speed is the same when the PC is free)
- when Filmora / CapCut / Premiere / an export / another app's ffmpeg (Caption Maker, Video Maker) is running,
  fewer parts run at the same time.  (IDLE priority is NOT used any more: on a busy PC it can stop a render completely.)
- small helper programs (FilmoraTray, updaters, services) do not count - only the editors themselves
- thread cap: 2 cores always stay free
Nothing about the picture changes - same looks, same quality.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

ENABLED = True
HEAVY = ("filmora", "capcut", "premiere", "afterfx", "resolve", "vegas", "handbrake", "obs64", "obs32",
         "davinci", "mediaencoder", "kdenlive", "shotcut", "clipchamp", "camtasia", "videoproc")
HELPERS = ("tray", "update", "helper", "service", "crash", "report", "launcher", "agent", "notif", "daemon", "host")
BELOW_NORMAL, IDLE = 0x00004000, 0x00000040

_lock = threading.Lock()
_mine: set[int] = set()          # ffmpeg pids started by this app
_cache = {"t": 0.0, "names": []}
_state = {"busy": [], "level": "normal"}


def cores() -> int:
    return max(1, os.cpu_count() or 4)


def threads_total() -> int:
    """threads all our ffmpeg together may use: keep 2 cores free (1 on small PCs)"""
    n = cores()
    if not ENABLED:
        return n
    return max(2, n - (2 if n >= 6 else 1))


def flags() -> int:
    return BELOW_NORMAL if (ENABLED and os.name == "nt") else 0


def busy(max_age: float = 4.0) -> list[str]:
    """names of other heavy video work running right now (cached a few seconds)"""
    if os.name != "nt" or not ENABLED:
        return []
    now = time.time()
    if now - _cache["t"] < max_age:
        return _cache["names"]
    names: list[str] = []
    try:
        r = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=8,
                           encoding="utf-8", errors="replace", creationflags=0x08000000)
        with _lock:
            mine = set(_mine)
        for line in (r.stdout or "").splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) < 2:
                continue
            nm = parts[0].strip('"')
            low = nm.lower()
            try:
                pid = int(parts[1].strip('"'))
            except ValueError:
                continue
            if low == "ffmpeg.exe" and pid not in mine:
                names.append("other ffmpeg (Caption / Video Maker / export)")
            elif any(h in low for h in HEAVY) and not any(w in low for w in HELPERS):
                names.append(nm.rsplit(".", 1)[0])
    except Exception:
        pass
    names = sorted(set(names))
    _cache.update(t=now, names=names)
    return names


def _set_prio(pid: int, cls: int) -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x0200 | 0x0400, False, pid)     # SET_INFORMATION | QUERY_INFORMATION
        if h:
            k.SetPriorityClass(h, cls)
            k.CloseHandle(h)
    except Exception:
        pass


def started(pid: int) -> None:
    with _lock:
        _mine.add(pid)
    if ENABLED and os.name == "nt":
        _set_prio(pid, BELOW_NORMAL)


def ended(pid: int) -> None:
    with _lock:
        _mine.discard(pid)


def status() -> dict:
    return {"on": ENABLED, "busy": list(_state["busy"]), "level": _state["level"], "cores": cores(),
            "threads": threads_total()}


def _watch() -> None:
    while True:
        time.sleep(3)
        try:
            with _lock:
                mine = list(_mine)
            if not mine or not ENABLED:
                _state.update(busy=[], level="normal")
                continue
            b = busy()
            lvl = "shared" if b else "normal"
            if _state["level"] == "idle":                    # (older builds) never leave a render at IDLE
                for pid in mine:
                    _set_prio(pid, BELOW_NORMAL)
            _state.update(busy=b, level=lvl)
        except Exception:
            pass


threading.Thread(target=_watch, daemon=True, name="smart-share").start()
