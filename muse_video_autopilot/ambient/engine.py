"""
Arjun Ambient Video Maker - render engine
Made by Arjun Tamang

Pipeline (fast, GPU friendly):
  1. Build ONE visual loop (footage shuffled + crossfades + motion + effect layer + logo),
     encoded once (NVENC / AMF / QSV / CPU).  The loop is seamless: it ends on the same
     frame it starts with.
  2. Repeat the loop for the whole audio length with stream copy (no re-encode) and mux
     the audio.  A 3-4 hour video therefore takes minutes, not a day.
"""
from __future__ import annotations

import hashlib
import json
import glob
import math
import os
import random
import zlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable, Optional

try:
    import share
except Exception:          # pragma: no cover
    share = None

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".wmv"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _nowin() -> dict:
    return {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}


# ---- every ffmpeg / ffprobe this app starts dies with it (Windows job object).  Before: Turn OFF / restart killed
# only python - the ffmpeg parts kept running and wrote into the same part files as the new run -> broken video
# (picture stops in the middle, sound goes on).
_JOB = {"h": None, "tried": False}


def _job_handle():
    if os.name != "nt":
        return None
    if _JOB["tried"]:
        return _JOB["h"]
    _JOB["tried"] = True
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.SetInformationJobObject.restype = wintypes.BOOL

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IOC(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]
        h = k32.CreateJobObjectW(None, None)
        if not h:
            return None
        info = EXT()
        info.Basic.LimitFlags = 0x2000 | 0x0800          # KILL_ON_JOB_CLOSE | BREAKAWAY_OK
        if not k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return None
        _JOB["h"], _JOB["k32"] = h, k32
    except Exception:
        _JOB["h"] = None
    return _JOB["h"]


def _job_add(proc) -> None:
    h = _job_handle()
    if not h:
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = _JOB["k32"]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject(h, int(proc._handle))
    except Exception:
        pass


if os.name == "nt" and not getattr(subprocess.Popen, "_aavm_job", False):
    class _JobPopen(subprocess.Popen):
        """subprocess.Popen that puts ffmpeg / ffprobe into the app's job (subprocess.run uses it too)."""
        _aavm_job = True

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            try:
                cmd = a[0] if a else kw.get("args")
                exe = cmd[0] if isinstance(cmd, (list, tuple)) else str(cmd)
                b = os.path.basename(str(exe)).lower()
                if "ffmpeg" in b or "ffprobe" in b:
                    _job_add(self)
            except Exception:
                pass
    subprocess.Popen = _JobPopen


def kill_leftover_ffmpeg(app_dir: str, log=lambda m: None) -> int:
    """ffmpeg left running by an earlier run of this app (it was stopped / restarted while making a video):
    stopped before anything new starts, so nothing writes into the files the new run makes."""
    if os.name != "nt":
        return 0
    ps = ("$ErrorActionPreference='SilentlyContinue';"
          "$alive=@{}; Get-Process | ForEach-Object { $alive[[int]$_.Id]=$_.ProcessName };"
          "Get-CimInstance Win32_Process -Filter \"Name='ffmpeg.exe' or Name='ffprobe.exe'\" | ForEach-Object {"
          " $pn=$alive[[int]$_.ParentProcessId]; \"$($_.ProcessId)`t$pn`t$($_.CommandLine)\" }")
    try:
        import base64
        enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=40, creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        log(f"leftover ffmpeg check skipped: {e}")
        return 0
    marks = [os.path.normcase(os.path.abspath(app_dir)), "\\aavm_"]
    n = 0
    for line in (r.stdout or "").splitlines():
        parts = line.split("\t", 2)
        if len(parts) < 3 or not parts[0].strip().isdigit():
            continue
        pid, parent, cmd = int(parts[0]), parts[1].strip().lower(), os.path.normcase(parts[2].replace("/", "\\"))
        if parent.startswith("python"):          # a running app owns it - left alone
            continue
        if not any(m_.lower() in cmd.lower() for m_ in marks):
            continue                             # not ours (Caption Maker, Video Maker, ...)
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20,
                           creationflags=CREATE_NO_WINDOW)
            n += 1
        except Exception:
            pass
    if n:
        log(f"stopped {n} ffmpeg left running from before (they would spoil the new video)")
    return n


def _popen_kwargs():
    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True,
          "encoding": "utf-8", "errors": "replace"}
    if os.name == "nt":
        kw["creationflags"] = CREATE_NO_WINDOW
    return kw


# --------------------------------------------------------------------------- tools
def find_tool(name: str, app_dir: Optional[Path] = None) -> Optional[str]:
    """ffmpeg / ffprobe: app folder (bin\\) first, then PATH."""
    exe = name + (".exe" if os.name == "nt" else "")
    if app_dir:
        cands = [app_dir / "bin" / exe, app_dir / exe, app_dir / "ffmpeg" / exe, app_dir / "ffmpeg" / "bin" / exe]
        # sibling apps inside "Arjun Software" ship their own ffmpeg
        for base in (app_dir.parent, app_dir.parent / "Arjun Software"):
            for sib in ("Arjun Caption Maker", "Arjun Video Maker", "Arjun Audio Generator"):
                cands += [base / sib / "ffmpeg" / "bin" / exe, base / sib / "ffmpeg" / exe, base / sib / "bin" / exe]
        for cand in cands:
            if cand.exists():
                return str(cand)
    p = shutil.which(name)
    return p


class ToolsMissing(RuntimeError):
    pass


# --------------------------------------------------------------------------- probing
def probe(ffprobe: str, path: str) -> dict:
    cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    p = subprocess.run(cmd, **_popen_kwargs())
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {p.stderr.strip()[:300]}")
    return json.loads(p.stdout or "{}")


def media_duration(ffprobe: str, path: str) -> float:
    info = probe(ffprobe, path)
    d = info.get("format", {}).get("duration")
    if d is None:
        for s in info.get("streams", []):
            if s.get("duration"):
                d = s["duration"]
                break
    return float(d or 0.0)


def has_alpha(ffprobe: str, path: str) -> bool:
    info = probe(ffprobe, path)
    for s in info.get("streams", []):
        if s.get("codec_type") == "video":
            pf = (s.get("pix_fmt") or "")
            return ("a" in pf and pf not in ("yuva420p10le",)) or pf.endswith("a") or "rgba" in pf or "yuva" in pf
    return False


# --------------------------------------------------------------------------- encoders
_ENCODER_CACHE: dict[str, bool] = {}


def encoder_works(ffmpeg: str, enc: str) -> bool:
    if enc in _ENCODER_CACHE:
        return _ENCODER_CACHE[enc]
    cmd = [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:r=30", "-t", "0.5",
           "-c:v", enc, "-f", "null", "-"]
    try:
        p = subprocess.run(cmd, timeout=40, **_popen_kwargs())
        ok = p.returncode == 0
    except Exception:
        ok = False
    _ENCODER_CACHE[enc] = ok
    return ok


ENCODER_ORDER = {
    "h264": ["h264_nvenc", "h264_amf", "h264_qsv", "libx264"],
    "hevc": ["hevc_nvenc", "hevc_amf", "hevc_qsv", "libx265"],
}


def pick_encoder(ffmpeg: str, codec: str = "h264", forced: str = "auto") -> str:
    if forced and forced != "auto":
        return forced
    for enc in ENCODER_ORDER.get(codec, ENCODER_ORDER["h264"]):
        if encoder_works(ffmpeg, enc):
            return enc
    return "libx264"


def encoder_args(enc: str, quality: str, fps: int) -> list[str]:
    """quality: 'high' | 'balanced' | 'fast'"""
    gop = fps  # 1 s GOP -> accurate -t cut when stream-copying the loop
    if quality == "source":                 # keep the footage's quality: near-lossless, high bitrate ceiling
        if enc.endswith("_nvenc"):
            return ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", "17", "-b:v", "0", "-maxrate", "45M",
                    "-bufsize", "90M", "-spatial-aq", "1", "-temporal-aq", "1", "-g", str(gop), "-bf", "2",
                    "-pix_fmt", "yuv420p"]
        if enc.endswith("_amf"):
            return ["-c:v", enc, "-quality", "quality", "-rc", "vbr_peak", "-b:v", "30M", "-maxrate", "50M",
                    "-g", str(gop), "-pix_fmt", "yuv420p"]
        if enc.endswith("_qsv"):
            return ["-c:v", enc, "-global_quality", "18", "-look_ahead", "0", "-g", str(gop), "-pix_fmt", "nv12"]
        if enc == "libx265":
            return ["-c:v", enc, "-preset", "medium", "-crf", "17", "-g", str(gop),
                    "-x265-params", "keyint=%d:min-keyint=%d:scenecut=0" % (gop, gop), "-pix_fmt", "yuv420p"]
        return ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-g", str(gop),
                "-keyint_min", str(gop), "-sc_threshold", "0", "-pix_fmt", "yuv420p"]
    q = {"high": 0, "balanced": 1, "fast": 2}.get(quality, 1)
    if enc.endswith("_nvenc"):
        preset = ["p6", "p4", "p2"][q]
        cq = ["20", "23", "26"][q]
        return ["-c:v", enc, "-preset", preset, "-rc", "vbr", "-cq", cq, "-b:v", "0",
                "-maxrate", "16M", "-bufsize", "32M", "-spatial-aq", "1", "-temporal-aq", "1",
                "-g", str(gop), "-bf", "2", "-pix_fmt", "yuv420p"]
    if enc.endswith("_amf"):
        qual = ["quality", "balanced", "speed"][q]
        return ["-c:v", enc, "-quality", qual, "-rc", "vbr_peak", "-b:v", "16M", "-maxrate", "30M",
                "-g", str(gop), "-pix_fmt", "yuv420p"]
    if enc.endswith("_qsv"):
        gq = ["21", "24", "27"][q]
        return ["-c:v", enc, "-global_quality", gq, "-look_ahead", "0", "-g", str(gop), "-pix_fmt", "nv12"]
    if enc == "libx265":
        preset = ["slow", "medium", "fast"][q]
        return ["-c:v", enc, "-preset", preset, "-crf", ["20", "23", "26"][q], "-g", str(gop),
                "-x265-params", "keyint=%d:min-keyint=%d:scenecut=0" % (gop, gop), "-pix_fmt", "yuv420p"]
    preset = ["slow", "medium", "veryfast"][q]
    return ["-c:v", "libx264", "-preset", preset, "-crf", ["19", "22", "25"][q], "-g", str(gop),
            "-keyint_min", str(gop), "-sc_threshold", "0", "-pix_fmt", "yuv420p"]


# --------------------------------------------------------------------------- settings
def _caption_busy() -> bool:
    """Caption Maker is making captions right now (it says so in %LOCALAPPDATA%\\ArjunGPU\\Caption_Maker.json while
    a run is going, refreshed every 10 s - an old file from a closed / crashed Caption Maker does not count)."""
    try:
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        with open(os.path.join(base, "ArjunGPU", "Caption_Maker.json"), encoding="utf-8") as f:
            j = json.load(f)
        return float(j.get("need_gb") or 0) > 0 and abs(time.time() - float(j.get("t") or 0)) < 45
    except Exception:
        return False


_TURN_LOCK = threading.Lock()


def _caption_turn(log, stopped) -> None:
    """15 Dec 2026 (Arjun: "same time kina sabai chalxa ... 5 min ma huni kam 15 min"): measured today, an Ambient
    render next to a Caption Maker run made the captions' burn 2.9x instead of 9.6x realtime (061: 21 min).
    Sharing makes both slow, so they take turns: a part that has not started yet waits while captions are being
    made (parts already running finish first).  The render goes on by itself when the captions are done."""
    if not _caption_busy():
        return
    with _TURN_LOCK:
        if not _caption_busy():
            return
        t0 = time.time()
        try:
            log("one app at a time: Caption Maker is making captions - the next part waits for it (ek choti eutai)")
        except Exception:
            pass
        quiet = 0
        while quiet < 3 and not stopped():
            time.sleep(3)
            quiet = 0 if _caption_busy() else quiet + 1
        try:
            log(f"Caption Maker done - rendering goes on (waited {int(time.time() - t0)} s)")
        except Exception:
            pass


@dataclass
class EffectLayer:
    path: str
    mode: str = "screen"      # screen | lighten | add | overlay (alpha)
    opacity: float = 1.0
    enabled: bool = True
    speed: float = 1.0        # 0.5 = slower
    name: str = ""            # label shown in the app
    lib: str = ""             # effect-library id (internal: the clip is already a perfect loop)


@dataclass
class Overlay:
    """Logo / watermark: an image or a text with its own font."""
    kind: str = "text"            # text | image
    enabled: bool = True
    text: str = ""
    font_path: str = ""           # .ttf / .otf (empty = default)
    font_size: int = 48
    color: str = "#FFFFFF"
    opacity: float = 0.9
    shadow: bool = True
    shadow_color: str = "#000000"
    path: str = ""                # image path (kind == image)
    width_pct: float = 14.0       # image width in % of frame width
    position: str = "top-right"   # top-left | top | top-right | left | center | right | bottom-left | bottom | bottom-right | custom
    margin_x: int = 48
    margin_y: int = 40
    x_pct: float = 50.0           # custom position: centre of the logo, % of frame width
    y_pct: float = 50.0
    motion: str = "none"          # none = stays in place | drift = appears now and then, slowly crosses the
                                  # picture from an empty corner to the other empty corner (through the middle)
    drift_seconds: float = 90.0   # one crossing takes about this long (60-120 s looks calm)
    drift_gap_min: float = 6.0    # minutes between two crossings (random between min and max)
    drift_gap_max: float = 12.0
    drift_first_min: float = 2.0  # first crossing after about this many minutes
    hop_min: float = 0.0          # motion "hop": 0 = a different free place on every video, N = also jump every N minutes


@dataclass
class FrameSettings:
    enabled: bool = False
    style: str = "rounded"        # rounded = full border with round corners | letterbox = top/bottom bars only
    border_px: int = 36           # thickness of the frame / bar height
    radius_px: int = 28           # inner corner radius (rounded style)
    color: str = "#000000"
    shrink: bool = True           # rounded: scale video into the frame (False = frame covers the edges)
    accent: str = "#D9B26A"       # thin lines / glow colour (framelib styles)
    random: bool = False          # a different frame style every video (from "styles")
    styles: list = field(default_factory=list)   # allowed styles for random (empty = all)


@dataclass
class AuthorSettings:
    """Author image (e.g. Napoleon Hill) on one side of the picture (22 Oct 2026).
    Order in the picture: footage -> colour -> author image -> effects -> frame -> logos.
    The colour never touches the photo; the effects (grain, dust, snow ...) always go over it."""
    enabled: bool = False
    folder: str = ""              # folder with the author photos (transparent PNG best) - a different one every video
    side: str = "left"            # left | right | center
    height_pct: float = 88.0      # photo height in % of the picture height
    edge_pct: float = 3.0         # gap from the side edge in % of the picture width
    bottom: bool = True           # sits on the bottom edge (else: in the middle, top to bottom)
    opacity: float = 1.0
    soft_edge: float = 0.0        # 0 = the photo exactly as it is (Arjun: nothing extra around it)
    bw: bool = False              # make the photo black & white
    zoom: bool = True             # very slow breathing zoom (about 3 %)
    zoom_seconds: float = 40.0    # one in-and-out
    x_pct: float = -1.0           # placed by hand (dragged on the preview): centre of the photo in % of the picture;
    y_pct: float = -1.0           # -1 = not placed by hand -> side / gap / bottom are used
    # 23 Nov 2026 (Napoleon Hill): photos made as full 16:9 canvases (person on one side) -> "frame" = fitted to the
    # picture like Filmora (scale 100 = fitted, x/y 0.5 = centre); size < 1 = smaller, still sitting on the bottom.
    # Per photo: positions.json in the photo folder {"file.png": [scale, x, y]} (his own Filmora numbers)
    mode: str = "auto"            # auto = cut-out placed by side / height | frame = full-canvas photo, Filmora transform
    frame_scale: float = 100.0
    frame_x: float = 0.5
    frame_y: float = 0.5
    frame_size: float = 1.0
    auto_fit: bool = True         # photo without positions.json numbers -> placed like his Filmora photos (head height / size / spot)
    subfolders: object = False    # True = all sub folders too, or a list of sub folder names (e.g. ["8", "9"])
    skip: list = field(default_factory=list)   # photo file names never used
    # author format (10 Dec 2026): the photo takes on the footage's colour a little (same world, still real),
    # flip = mirror the photo so the person faces the text ("no" | "yes" | "right" = only when it sits on the right)
    match: bool = False
    match_k: float = 0.22
    flip: str = "no"


def _hex_rgb(c: str) -> tuple[int, int, int]:
    c = (c or "#000000").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return 0, 0, 0


def _ff_color(c: str, alpha: float = 1.0) -> str:
    r, g, b = _hex_rgb(c)
    a = max(0.0, min(1.0, alpha))
    return f"0x{r:02X}{g:02X}{b:02X}@{a:.3f}"


def _aa(a) -> str:
    """18 Dec 2026 (speed, same picture): an effect layer at full strength needs no alpha mixer - colorchannelmixer
    aa=1.000 changes no pixel but cost ~30% of each overlay's time (measured: pixel-identical output, PSNR inf)."""
    try:
        a = float(a)
    except (TypeError, ValueError):
        return ",colorchannelmixer=aa=1.000"
    return "" if a >= 0.9995 else f",colorchannelmixer=aa={a:.3f}"


def _ff_escape_text(t: str) -> str:
    # drawtext escaping: \ : ' % and also the filtergraph specials , ; [ ]
    out = []
    for ch in t:
        if ch in "\\:'%,;[]":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def _ff_escape_path(p: str) -> str:
    p = p.replace("\\", "/")
    return p.replace(":", "\\:").replace("'", "\\'")


@dataclass
class RenderSettings:
    width: int = 1920
    height: int = 1080
    fps: int = 30
    codec: str = "h264"            # h264 | hevc
    encoder: str = "auto"
    quality: str = "source"        # source (= as the footage, near lossless) | high | balanced | fast
    loop_minutes: float = 8.0      # length of the visual loop
    clip_seconds: float = 12.0     # seconds each footage clip plays
    smooth_fps: bool = False       # Muse v8.0: blend frames of 24/25/50 fps clips instead of repeating them
    cut_random: bool = False       # 31 Dec 2026 (Arjun, Muse): footage cut into random 1-5 s pieces like his randomizer -
    cut_min: float = 1.0           #   every piece from another clip, each at a random place inside it (no piece is
    cut_max: float = 5.0           #   ever used twice; a clip gives a few pieces from different parts)
    crossfade: float = 1.5         # seconds
    motion: str = "pan"            # none | pan | zoom
    motion_strength: float = 8.0   # percent
    random_start: bool = True      # random in-point inside longer clips
    new_order_each_video: bool = True
    mode: str = "unique"           # unique = play footage straight through, never repeat | loop = short loop repeated
    scene_threshold: float = 0.35  # scene-change sensitivity for "discard the rest of the shot"
    scene_lookahead: float = 150.0 # seconds to search for the next shot boundary after a video ends
    allow_footage_repeat: bool = False   # False = never loop footage; a video with too little fresh footage is skipped
    trim_used_footage: bool = False      # after each video: cut the used part off the footage file (old file -> "_used" folder)
    move_used_footage: bool = False      # after each video: fully used footage files -> "_used" folder (the rest stays fresh)
    effect_mix: int = 2            # 0 = use every enabled effect; N = pick N enabled effects at random per video
    effect_vary: bool = True       # small random change of opacity / speed per video (looks different each time)
    fx_strength: float = 0.4       # how strongly the effects show (their opacity): 0.4 = soft, seen but not loud
    fx_cap: float = 0.0            # 26 Dec 2026 (Arjun, Hill channels): highest opacity ANY effect may have - library /
                                   # own clips and the look's own overlays; 0 = no cap.  "just thorai, ekdam light"
    delete_used_footage: bool = False   # Arjun (20 Oct 2026, opt-in): fully used footage files (and the old copies a cut
                                        # leaves in "_used") are deleted for good after the videos - frees the disk
    footage_cut_after: bool = True # Arjun's rule: when the channel's queued videos are all done, the used footage is cut off
                                   # (old file -> Recycle Bin) and only the rest stays - the next video starts at its beginning
    look_amount: float = 0.0       # colour look strength: 0 = auto (random per video), 0.1-1.0 = this much (+-4 % per video)
    black_layer: float = 0.0       # a soft black layer over the picture (like Filmora's black solid + opacity): 0-0.3
    edge_dark: float = 0.0         # darker edges, bright middle (vignette): 0 = off, 1 = strong
    # footage treatment (all OFF = original footage untouched)
    ft_zoom: bool = False          # slow "breathing" zoom in/out (big spiritual channels do this)
    ft_zoom_pct: float = 3.0       # max zoom %
    ft_zoom_period: float = 60.0   # seconds per zoom cycle
    ft_crossfade: bool = False     # every shot dissolves softly into the next one (shot changes found automatically)
    ft_crossfade_sec: float = 1.5
    ft_fade_in: float = 0.0        # seconds from black at the start
    ft_fade_out: float = 0.0       # seconds to black at the end
    ft_speed: bool = False         # random speed 0.95-1.05 per video
    ft_sharpen: float = 0.0        # 0 = off .. 1 = strong
    # natural / human touch (every value different per video, always subtle)
    nat_on: bool = True            # master switch
    nat_camera: bool = True        # hand-held camera: slow drift + tiny sway, like a person holding it
    nat_light: bool = True         # light breathes a little + now and then a soft cloud shadow passes
    nat_glow: bool = True          # soft glow around bright parts (bloom / halation, like a real lens)
    nat_day: bool = True           # mood moves slowly over the whole video (towards evening warm or night cool)
    nat_grain: bool = True         # fine film grain, own pattern per video
    nat_transitions: bool = True   # shot changes differ: soft dissolve, short dip, a soft light touch
    parallel_parts: int = 0        # 0 = auto (CPU cores / 2, max 6), 1 = single pass
    part_minutes: float = 10.0     # minimum minutes per part
    low_priority: bool = False     # run ffmpeg below normal priority (other apps stay smooth)
    lut_fast: bool = False         # nearest-neighbour LUT (2x faster, tiny banding risk)
    safe_mode: bool = True         # clamp every random change to a subtle, broadcast-safe range
    qc_frames: bool = True         # save 6 frames + recipe json per finished video into output\_qc
    # look randomizer: every video gets its own subtle look (reuse-safe)
    look_random: bool = True
    look_style: str = "mix"        # mix = every video another source (colour library light+dark / Facebook + Filmora / CapCut LUTs /
                                   # Filmora recipes) | library = one of 1,200 subtle looks | filmora | simple | custom
    dim_auto: bool = True          # mix: the black layer follows the footage (bright footage a little more, dark footage none)
    look_tone: str = "bright"      # bright = only light, colourful looks (like the Facebook reels) | mix = light + dark | moody = dark looks
    colour_source: str = "all"     # mix from: all | facebook (FB page looks) | filmora (Filmora looks + recipes) | capcut | library | bw (black & white, Napoleon Hill style)
    effects_on: bool = True        # False = colour only: no effect clips / particles on top
    tint_colors: list[str] = field(default_factory=lambda: ["#FF3B3B", "#36D97A", "#2FC7C7", "#FFC24D", "#B56BFF", "#FF7A3B"])
    tint_min: float = 8.0          # % opacity of the tint
    tint_max: float = 18.0
    tint_gradient_chance: float = 0.5   # chance that two colours are mixed as a gradient
    flip_random: bool = True       # mirror the footage on some videos
    crop_random: float = 4.0       # up to this % of random crop / zoom
    footage_sound: bool = False    # the footage's own sound (OFF = muted, only voice + music)
    footage_sound_db: float = -20.0
    thumbnail: bool = True         # save the best-looking frame as '<video> thumbnail.jpg'
    logo_vary: bool = True         # logos a tiny bit different per video (place / size / strength)
    look_change_min: float = 0.0   # 0 = one colour pair + effect pair for the whole video (default);
                                   # N = also change them every ~N minutes inside the video, at a shot change
    colour_strength: str = "strong"  # strong = clear mood change like a Filmora filter | soft = footage stays near natural
    colour_layers: int = 2         # 2 = two colour looks stacked (second one softer) like two filter tracks in Filmora
    dim_pct: float = 0.0           # black layer over the footage at N % (calms bright footage so effects do not over-light)
    join_dedupe: bool = False      # (off since 19 Oct 2026: no scene search - the 1-2 min cut rule keeps pictures apart)
    old_film: float = 0.0          # old movie look 0..1: film grain + projector flicker + gentle gate weave + vignette
    grain: float = 0.0             # film grain strength 0..20 (0 = off) — CPU heavy, keep 0 for speed
    vignette: float = 0.5          # 0 = off .. 1 = strong
    hue_jitter: float = 4.0        # degrees
    sat_jitter: float = 0.08
    contrast_jitter: float = 0.05
    audio_fade_out: float = 0.0    # seconds, 0 = off (voice stays exactly as given)
    audio_keep: bool = True        # voice + music exactly as given: copy when possible, else 320k at its own sample rate
    match_source: bool = True      # output size + fps = the footage's own (no up/down scaling)
    audio_bitrate: str = "192k"
    loudnorm: bool = False         # normalize voice to -14 LUFS (YouTube level)
    color_grade: str = "none"      # none | warm | cool | cinematic | soft
    restyle_music: bool = False    # finished video in the queue: also lay the background music under its own sound
    restyle_motion: bool = False   # finished video in the queue: also the soft hand-held camera move
    restyle_logos: bool = True     # finished video: put this channel's logos / moving watermark on it
    restyle_frame: bool = True     # finished video: put this channel's frame on it
    restyle_darken: bool = False   # finished video: also the channel's black layer (off = keep its own brightness)
    restyle_colour: bool = True    # finished video: colour look + natural touch (off = picture untouched, e.g. logo only)
    # Napoleon Hill format (23 Nov 2026) - all OFF by default, only the Hill template turns them on
    hill_captions: str = ""        # folder with the videos' .srt files (192.mp4 -> 192.docx.srt): Hill-style captions
    hill_spectrum: bool = False    # audio spectrum (mirrored bars, lower right) from the video's own voice
    bw_footage_only: bool = False  # B&W channel: only the footage goes grey - author photo + effects keep their own look
    hill_sets_only: bool = False   # B&W channel: look + effects ONLY from his own Napoleon Hill Filmora sets (HILL-T..),
                                   # a different set every video - no library looks / library effects
    author_top: bool = False       # author photo above every effect (effects under the photo, 24 Nov 2026)
    # author format (10 Dec 2026) - OSHO BODH (fixed title) / JUNG MIND (captions + waveform + subscribe).
    # All OFF by default: only the author templates turn them on.
    author_fx: str = ""            # light effect over the author too: "" off | auto (new one every video) |
                                   # grain | grain_flicker | soft | warm_dust
    author_title: str = ""         # fixed title beside the author: "" off | {file} = the voice file's name | own text
    author_title2: str = ""        # small line under the title (e.g. the teacher's name)
    author_title_color: str = "#FFE23C"
    author_caps: str = ""          # folder with the .srt files (same name as the voice) -> captions in the free side
    author_cap_style: str = "white_lower"   # white_lower | yellow_italic | caps_pink | auto (new one every video)
    author_wave: bool = False      # waveform bars from the voice, under the captions (free side)
    author_subscribe: bool = False # red SUBSCRIBE pill now and then (first at 0:20)


@dataclass
class ColorFilter:
    """A LUT: .cube file or a Hald CLUT png (captured from CapCut / Filmora filters)."""
    path: str
    name: str = ""
    enabled: bool = True
    strength_min: float = 50.0    # % — random strength per video between min and max
    strength_max: float = 90.0


@dataclass
class MusicSettings:
    enabled: bool = False
    folder: str = ""              # background music folder(s), '|' separated, one track picked at random per video
    volume_db: float = -18.0      # polish style: music level under the voice
    level_db: float = 0.0         # as made: level change (0 = exactly as you made it)
    fade_in: float = 0.0          # 0 = the music starts exactly as made
    fade_out: float = 8.0         # only at the very end of the video (music is cut there)
    loop: bool = True             # (old) repeat the track for the whole video
    style: str = "as_is"          # as_is = the music exactly as you made it (only the level) | polish = gentle EQ that
                                  # leaves room for the voice
    duck: bool = False            # music goes a little softer while the voice speaks (sidechain)
    short_fill: str = "playlist"  # music shorter than the video: playlist = next tracks from the folder (no repeat until
                                  # all were played) | loop = the same track again, seamless (crossfaded loop point)
    gap_sec: float = 0.0          # playlist: 0 = tracks joined exactly as made | >0 = soft fade between two tracks

    skip: list = field(default_factory=list)   # tracks (file names) never used
    random_start: bool = True     # start the first track at a random point (same music sounds different per video) -
                                  # Arjun (20 Oct 2026): random by default
    order: str = "random"         # random = a different track each video (every track once before any repeats)
                                  # in_order = by file name (bg1, bg2, bg3 ...) - each new video starts with the next track
    tracks_per_video: int = 0     # Arjun (12 Nov 2026, "bg music over use"): 0 = as many tracks as the video needs |
                                  # 1 = one track looped | N = only N tracks, played in turn and repeated; the next video
                                  # gets tracks not used yet (rotation over the whole folder)
    switch_min: float = 0.0       # 0 = a track plays to its end | X = the next track comes every X minutes (soft fade)


@dataclass
class Project:
    footage_folder: str = ""
    footage_files: list[str] = field(default_factory=list)   # explicit list (optional)
    effects: list[EffectLayer] = field(default_factory=list)
    overlays: list[Overlay] = field(default_factory=list)
    frame: FrameSettings = field(default_factory=FrameSettings)
    author: AuthorSettings = field(default_factory=AuthorSettings)
    render: RenderSettings = field(default_factory=RenderSettings)
    combos: list[list[int]] = field(default_factory=list)   # allowed effect combinations (indexes into effects)
    filters: list["ColorFilter"] = field(default_factory=list)
    filter_chance: float = 1.0     # chance a video gets a filter at all (0..1)
    lib_effects: bool = True       # effect library: every video gets a matching pair from 1,575 built-in effects
    lib_effect_styles: list[str] = field(default_factory=list)    # allowed styles (empty = all)
    lib_effect_count: int = 2      # 1, 2 or 3 library effects per video
    lib_mix_own: bool = True       # your own effect clips are picked together with the library ones
    lib_fx_match: bool = True      # pick effects that fit the footage (dark -> stars / glow, bright -> petals / sun)
    lib_effect_rich: bool = False  # also use the "rich" (busy) versions
    lib_look_families: list[str] = field(default_factory=list)    # allowed look families (empty = all)
    lib_fx_fav: list[str] = field(default_factory=list)            # starred effects (Library page)
    lib_fx_ban: list[str] = field(default_factory=list)            # hidden effects - never used
    lib_fx_fav_only: bool = False
    lib_look_fav: list[str] = field(default_factory=list)
    lib_look_ban: list[str] = field(default_factory=list)
    lib_look_fav_only: bool = False
    lib_fx_lock: list[str] = field(default_factory=list)   # 🔒 these effects in EVERY video of the channel (repeat allowed)
    lib_look_lock: str = ""                                 # 🔒 this colour look in EVERY video of the channel
    #   (library id, or "lut:bank:<id>" / "lut:<file>" for a Facebook / Filmora / CapCut look - 11 Nov 2026)
    lib_music_lock: str = ""                                # 🔒 every video starts with this music track (file name)
    lib_nat_lock: int = 0                                   # 🔒 this natural touch (hand-held, light ...) in every video
    recipe_ban: list[str] = field(default_factory=list)          # Filmora recipes switched off (ids like "F07")
    music: "MusicSettings" = field(default_factory=lambda: MusicSettings())
    audio_files: list[str] = field(default_factory=list)
    output_folder: str = ""
    name_pattern: str = "{audio}"
    after_to: str = ""            # when a video is done: "cap:<caption template>" / "flow:<Arjun Software flow>" / ""
    after_when: str = "all"       # all = sent when ALL queued videos are done (one app at a time - the GPU is never
                                  # shared with Caption Maker / Automation) | each = right after every video

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @staticmethod
    def from_json(text: str) -> "Project":
        d = json.loads(text)
        p = Project()
        p.footage_folder = d.get("footage_folder", "")
        p.footage_files = list(d.get("footage_files", []))
        p.effects = [EffectLayer(**{k: v for k, v in e.items() if k in EffectLayer.__dataclass_fields__})
                     for e in d.get("effects", [])]
        p.overlays = [Overlay(**{k: v for k, v in o.items() if k in Overlay.__dataclass_fields__})
                      for o in d.get("overlays", [])]
        p.frame = FrameSettings(**{k: v for k, v in d.get("frame", {}).items() if k in FrameSettings.__dataclass_fields__})
        p.author = AuthorSettings(**{k: v for k, v in (d.get("author") or {}).items() if k in AuthorSettings.__dataclass_fields__})
        p.combos = [[int(i) for i in c] for c in d.get("combos", []) if isinstance(c, list)]
        p.filters = [ColorFilter(**{k: v for k, v in o.items() if k in ColorFilter.__dataclass_fields__})
                     for o in d.get("filters", []) if o.get("path")]
        p.filter_chance = float(d.get("filter_chance", 1.0))
        p.lib_effects = bool(d.get("lib_effects", True))
        p.lib_effect_styles = [str(x) for x in d.get("lib_effect_styles", []) or []]
        p.lib_fx_match = bool(d.get("lib_fx_match", True))
        p.lib_mix_own = bool(d.get("lib_mix_own", True))
        p.lib_effect_count = int(d.get("lib_effect_count", 2) or 2)
        p.lib_effect_rich = bool(d.get("lib_effect_rich", False))
        p.lib_look_families = [str(x) for x in d.get("lib_look_families", []) or []]
        for k in ("lib_fx_fav", "lib_fx_ban", "lib_look_fav", "lib_look_ban", "recipe_ban"):
            setattr(p, k, [str(x) for x in d.get(k, []) or []])
        p.lib_fx_fav_only = bool(d.get("lib_fx_fav_only", False))
        p.lib_look_fav_only = bool(d.get("lib_look_fav_only", False))
        p.lib_fx_lock = [str(x) for x in d.get("lib_fx_lock", []) or []][:3]
        p.lib_look_lock = str(d.get("lib_look_lock", "") or "")
        p.lib_music_lock = str(d.get("lib_music_lock", "") or "")
        try:
            p.lib_nat_lock = int(d.get("lib_nat_lock", 0) or 0)
        except (TypeError, ValueError):
            p.lib_nat_lock = 0
        p.music = MusicSettings(**{k: v for k, v in d.get("music", {}).items() if k in MusicSettings.__dataclass_fields__})
        p.render = RenderSettings(**{k: v for k, v in d.get("render", {}).items() if k in RenderSettings.__dataclass_fields__})
        p.audio_files = list(d.get("audio_files", []))
        p.output_folder = d.get("output_folder", "")
        p.name_pattern = d.get("name_pattern", "{audio}")
        p.after_to = d.get("after_to", "") or ""
        p.after_when = d.get("after_when", "all") if d.get("after_when") in ("all", "each") else "all"
        return p


# --------------------------------------------------------------------------- Filmora / CapCut effect batches
def import_effect_batches(app_dir, ffmpeg: str, ffprobe: str, log=print, stop=lambda: False) -> int:
    """effects\\*fx_batch*.mp4 = many effects exported one after another on black (each N s, default 20).
    Cut them into single clips in effects\\filmora\\, skip empty ones and ones that cover too much of the picture,
    then move the batch to effects\\_imported\\.  Names come from '<batch>.txt' (one name per line) if present."""
    import re as _re
    ed = Path(app_dir) / "effects"
    out_dir = ed / "filmora"
    done_dir = ed / "_imported"
    made = 0
    for bf in sorted(ed.glob("*fx_batch*.mp4")):
        if stop():
            break
        try:
            if time.time() - bf.stat().st_mtime < 60:
                continue                                  # still being exported
            m = _re.search(r"_s(\d+)", bf.stem)
            L = float(m.group(1)) if m else 20.0
            dur = media_duration(ffprobe, str(bf))
            n = int(round(dur / L))
            names = []
            nf = bf.with_suffix(".txt")
            if nf.exists():
                names = [x.strip() for x in nf.read_text(encoding="utf-8").splitlines() if x.strip()]
            out_dir = ed / ("capcut" if bf.stem.lower().startswith("capcut") else "filmora")
            out_dir.mkdir(parents=True, exist_ok=True)
            idx = {}
            ip = out_dir / "index.json"
            try:
                idx = json.loads(ip.read_text(encoding="utf-8"))
            except Exception:
                pass
            log(f"importing {bf.name}: {n} effects")
            for i in range(n):
                if stop():
                    return made
                t0 = i * L
                # 8 small grey frames: empty (black) or too strong (covers the picture)?
                pr = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{t0 + 1:.2f}",
                                     "-t", f"{max(1.0, L - 2):.2f}", "-i", str(bf), "-vf",
                                     f"fps={8 / max(1.0, L - 2):.4f},scale=160:90:flags=area,format=gray", "-f", "rawvideo", "-"],
                                    capture_output=True, timeout=300, **_nowin())
                px = pr.stdout
                FS = 160 * 90
                if len(px) < FS:
                    continue
                frames = [px[k:k + FS] for k in range(0, len(px) - FS + 1, FS)]
                mean = sum(sum(f) / len(f) for f in frames) / len(frames)
                peak = max(max(f) for f in frames)
                lit = sum(sum(1 for v in f if v > 40) / len(f) for f in frames) / len(frames)
                nm = names[i] if i < len(names) else f"{bf.stem} {i + 1}"
                # small fingerprint (8 frames x 16x9) -> the same effect exported twice is kept once
                sig = bytes(int(sum(f[(yy * 10 + dy) * 160 + xx * 10 + dx] for dy in (2, 7) for dx in (2, 7)) / 4)
                            for f in frames[:8] for yy in range(9) for xx in range(16))
                dup = False
                for v in idx.values():
                    o_ = bytes.fromhex(v.get("sig", "")) if v.get("sig") else b""
                    if len(o_) == len(sig) and sum(abs(a - b) for a, b in zip(o_, sig)) / \
                            (sum(o_) + sum(sig) + 1) < 0.12:
                        dup = True
                        break
                if dup:
                    log(f"  skip {nm}: same as one already imported")
                    continue
                if peak < 18:
                    log(f"  skip {nm}: empty on black")
                    continue
                if mean > 45 or lit > 0.5:
                    log(f"  skip {nm}: too strong (covers the picture)")
                    continue
                safe = "".join(ch if ch.isalnum() else "_" for ch in nm)[:50]
                op = out_dir / f"{safe}.mp4"
                k = 2
                while op.exists():
                    op = out_dir / f"{safe}_{k}.mp4"
                    k += 1
                subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{t0 + 0.3:.3f}",
                                "-t", f"{L - 0.6:.3f}", "-i", str(bf), "-an", "-c:v", "libx264", "-preset", "veryfast",
                                "-crf", "17", "-pix_fmt", "yuv420p", str(op)], capture_output=True, timeout=600, **_nowin())
                if op.exists() and op.stat().st_size > 1000:
                    idx[op.name] = {"name": nm, "mean": round(mean, 1), "cover": round(lit, 2),
                                    "from": bf.name, "sig": sig.hex()}
                    made += 1
            tmp = ip.with_suffix(".tmp")
            tmp.write_text(json.dumps(idx, indent=1), encoding="utf-8")
            os.replace(tmp, ip)
            done_dir.mkdir(exist_ok=True)
            shutil.move(str(bf), str(done_dir / bf.name))
            if nf.exists():
                shutil.move(str(nf), str(done_dir / nf.name))
            log(f"imported {bf.name}: {made} effects ready")
        except Exception as e:
            log(f"effect batch {bf.name} failed: {e}")
    return made


FILTER_CAP = (6, 4, 528, 108)        # hald level, block size, x, y of the capture square in a 1920x1080 picture


def make_filter_capture_png(ffmpeg: str, out_png: str) -> str:
    """1920x1080 picture with a colour test square (Hald level 6, every colour a 4x4 block = survives video
    compression). Put it on the Filmora / CapCut timeline, lay filters over it, export -> import_filter_batches."""
    lv, bs, x, y = FILTER_CAP
    n = lv ** 3
    subprocess.run([ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"haldclutsrc={lv}",
                    "-frames:v", "1", "-vf", f"scale={n * bs}:{n * bs}:flags=neighbor,pad=1920:1080:{x}:{y}:color=0x808080",
                    "-pix_fmt", "rgb24", out_png], capture_output=True, timeout=60, **_nowin())
    return out_png


def import_filter_batches(app_dir, ffmpeg: str, ffprobe: str, log=print, stop=lambda: False) -> int:
    """filters\\*lut_batch*.mp4 = the capture picture with one filter after another (each N s, default 2).
    Every filter -> filters\\filmora\\<name>.cube (softened to 75 %, too-wild ones skipped)."""
    import re as _re
    try:
        import numpy as np
    except Exception:
        return 0
    lv, bs, x0, y0 = FILTER_CAP
    n = lv ** 3
    N = lv * lv
    fd = Path(app_dir) / "filters"
    out_dir = fd / "filmora"
    done_dir = fd / "_imported"
    made = 0
    ident = np.stack(np.meshgrid(np.arange(N), np.arange(N), np.arange(N), indexing="ij"), -1)[..., ::-1].reshape(-1, 3) / (N - 1)
    for bf in sorted(fd.glob("*lut_batch*.mp4")):
        if stop():
            break
        try:
            if time.time() - bf.stat().st_mtime < 60:
                continue
            m = _re.search(r"_s(\d+(?:\.\d+)?)", bf.stem)
            L = float(m.group(1)) if m else 2.0
            cnt = int(round(media_duration(ffprobe, str(bf)) / L))
            names = []
            nf = bf.with_suffix(".txt")
            if nf.exists():
                names = [t.strip() for t in nf.read_text(encoding="utf-8").splitlines() if t.strip()]
            out_dir = fd / ("capcut" if bf.stem.lower().startswith("capcut") else "filmora")
            out_dir.mkdir(parents=True, exist_ok=True)
            ip = out_dir / "index.json"
            try:
                idx = json.loads(ip.read_text(encoding="utf-8"))
            except Exception:
                idx = {}
            seen = []                                    # filters already in the library -> no duplicates
            for cf in out_dir.glob("*.cube"):
                try:
                    vals = np.loadtxt(str(cf), skiprows=2)
                    if vals.shape == (N ** 3, 3):
                        seen.append(vals)
                except Exception:
                    pass
            log(f"importing colour filters {bf.name}: {cnt}")
            for i in range(cnt):
                if stop():
                    return made
                pr = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{i * L + L / 2:.3f}",
                                     "-i", str(bf), "-frames:v", "1", "-vf",
                                     f"scale=1920:1080,crop={n * bs}:{n * bs}:{x0}:{y0},format=rgb24", "-f", "rawvideo", "-"],
                                    capture_output=True, timeout=120, **_nowin())
                if len(pr.stdout) < (n * bs) ** 2 * 3:
                    continue
                im = np.frombuffer(pr.stdout[:(n * bs) ** 2 * 3], np.uint8).reshape(n * bs, n * bs, 3).astype(np.float64)
                c = bs // 2
                smp = (im[c - 1::bs, c - 1::bs] + im[c::bs, c::bs]) / 2 / 255.0      # centre of every block
                lut = smp.reshape(-1, 3)                                              # hald order = .cube order
                d = np.abs(lut - ident).mean()
                nm = names[i] if i < len(names) else f"{bf.stem} {i + 1}"
                if d < 0.018:
                    log(f"  skip {nm}: no colour change")
                    continue
                if d > 0.16:
                    log(f"  skip {nm}: too wild")
                    continue
                soft = np.clip(ident + 0.5 * (lut - ident), 0, 1)
                if any(np.abs(soft - v).mean() < 0.006 for v in seen):
                    log(f"  skip {nm}: same as one already imported")
                    continue
                seen.append(soft)
                safe = "".join(ch if ch.isalnum() else "_" for ch in nm)[:50]
                op = out_dir / f"{safe}.cube"
                k = 2
                while op.exists():
                    op = out_dir / f"{safe}_{k}.cube"
                    k += 1
                with open(op, "w", encoding="ascii") as f:
                    f.write(f'TITLE "{safe}"\nLUT_3D_SIZE {N}\n')
                    f.write("\n".join(f"{a:.5f} {b:.5f} {e:.5f}" for a, b, e in soft) + "\n")
                idx[op.name] = {"name": nm, "change": round(float(d), 3), "from": bf.name}
                made += 1
            tmp = ip.with_suffix(".tmp")
            tmp.write_text(json.dumps(idx, indent=1), encoding="utf-8")
            os.replace(tmp, ip)
            done_dir.mkdir(exist_ok=True)
            shutil.move(str(bf), str(done_dir / bf.name))
            if nf.exists():
                shutil.move(str(nf), str(done_dir / nf.name))
            log(f"imported {bf.name}: {made} colour filters ready")
        except Exception as e:
            log(f"filter batch {bf.name} failed: {e}")
    return made


def shared_filter_luts(app_dir) -> list[tuple[str, str]]:
    out = []
    fd = Path(app_dir) / "filters"
    subs = ["filmora", "capcut"] + sorted(x.name for x in fd.iterdir() if x.is_dir() and not x.name.startswith("_")
                                          and x.name.lower() not in ("filmora", "capcut")) if fd.is_dir() else []
    for sub in subs:
        d = fd / sub
        if not d.is_dir():
            continue
        try:
            idx = json.loads((d / "index.json").read_text(encoding="utf-8"))
        except Exception:
            idx = {}
        for f in sorted(d.glob("*.cube")):
            if (idx.get(f.name) or {}).get("disabled"):
                continue
            out.append((str(f.resolve()), (idx.get(f.name) or {}).get("name") or f.stem.replace("_", " ")))
    return out


def source_of(path, app_dir=None) -> str:
    """Where a clip / LUT comes from, as the user knows it: Filmora, CapCut, Facebook, Library (app's own bank) or
    Own (a file he added himself).  Shown in front of every colour / effect name so he always knows the source."""
    try:
        p = Path(str(path))
        names = {"filmora": "Filmora", "capcut": "CapCut", "facebook": "Facebook", "library": "Library", "recipes": "Filmora recipe", "bw": "B&W",
                 "ovl": "Filmora recipe", "cubes": "Filmora recipe"}
        for part in reversed(p.parts[:-1]):
            k = part.lower()
            if k in names:
                return names[k]
        if app_dir and str(p).lower().startswith(str(Path(app_dir)).lower()):
            return "Library"
    except Exception:
        pass
    return "Own"


def shared_effect_clips(app_dir) -> list[tuple[str, str]]:
    """(path, name) of effect clips every channel can use: effects\\filmora\\ and effects\\library\\."""
    out = []
    for sub in ("filmora", "capcut", "library"):
        d = Path(app_dir) / "effects" / sub
        if not d.is_dir():
            continue
        try:
            idx = json.loads((d / "index.json").read_text(encoding="utf-8"))
        except Exception:
            idx = {}
        for f in sorted(d.glob("*.mp4")):
            meta = idx.get(f.name) or {}
            if float(meta.get("mean", 0) or 0) > 45 or float(meta.get("cover", 0) or 0) > 0.5:
                continue                               # covers too much of the picture -> not used (too "over")
            out.append((str(f.resolve()), meta.get("name") or f.stem.replace("_", " ")))
    return out


_RECIPE_FX_CACHE: dict = {}


def recipe_effect_clips(app_dir) -> dict:
    """Every overlay / effect clip from the Filmora recipes (recipes\\ovl): {abs path: {name, kind, alpha}}.
    They join the normal effect pool, so they show with every colour - not only inside their own Filmora set.
    kind: ovl = colour top / alpha bottom clip, add = screen clip, ovr = overlay-blend clip.  alpha = the opacity
    it had in Filmora (the highest one used)."""
    p = Path(app_dir) / "recipes" / "recipes.json"
    try:
        mt = p.stat().st_mtime
    except OSError:
        return {}
    c = _RECIPE_FX_CACHE.get(str(p))
    if c and c[0] == mt:
        return c[1]
    out: dict = {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        best: dict = {}
        for r in d.get("recipes", []):
            for op in r.get("ops", []):
                if op.get("op") in ("ovl", "add", "ovr") and op.get("file"):
                    best[op["file"]] = max(best.get(op["file"], 0.0), float(op.get("alpha", 1.0) or 1.0))
        for a in (d.get("assets") or {}).values():
            k = a.get("kind")
            f = a.get("file")
            if k not in ("ovl", "add", "ovr") or not f:
                continue
            fp = (Path(app_dir) / "recipes" / f)
            if not fp.exists():
                continue
            if a.get("disabled"):
                continue
            out[str(fp.resolve())] = {"name": a.get("title") or fp.stem.replace("_", " "), "kind": k,
                                      "alpha": max(0.05, min(1.0, best.get(f, float(a.get("alpha", 1.0) or 1.0))))}
    except Exception:
        out = {}
    _RECIPE_FX_CACHE[str(p)] = (mt, out)
    return out


# --------------------------------------------------------------------------- helpers
SKIP_DIR_WORDS = ("effect", "overlay", "audio", "audtio", "music", "bg", "logo", "output", "done", "cache", "_rest", "filter", "_used")


def _split_folders(folder) -> list[str]:
    if isinstance(folder, (list, tuple)):
        return [f for f in folder if f]
    return [f.strip() for f in str(folder or "").split("|") if f.strip()]


def list_footage(folder, recursive: bool = False) -> list[str]:
    """Video/image files of one or more folders (joined with '|'). Sub-folders named like
    effect / audio / music / logo / output are never scanned, so overlays don't end up as footage."""
    out = []
    for fo in _split_folders(folder):
        if not os.path.isdir(fo):
            continue
        for root, dirs, files in os.walk(fo):
            if not recursive:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if not any(w in d.lower() for w in SKIP_DIR_WORDS)]
            for f in sorted(files):
                if Path(f).suffix.lower() in VIDEO_EXT | IMAGE_EXT:
                    out.append(os.path.join(root, f))
    old = superseded_footage(out)
    return [x for x in out if x not in old]


_REST_RE = re.compile(r"\s*\[rest(?: \d+)?\]$")


def superseded_footage(paths: list[str]) -> set[str]:
    """Older copies left by 'cut the used part off': for 'X.mp4' / 'X [rest].mp4' / 'X [rest 2].mp4' in one folder
    only the newest file is the real footage - the older ones still hold footage that was already used."""
    fam: dict = {}
    for p in paths:
        st = Path(p).stem
        base = _REST_RE.sub("", st)
        fam.setdefault((os.path.dirname(os.path.abspath(p)).lower(), base.lower()), []).append(p)
    old = set()
    for (_d, _b), group in fam.items():
        if len(group) < 2 or not any(_REST_RE.search(Path(x).stem) for x in group):
            continue
        try:
            group = sorted(group, key=lambda x: os.path.getmtime(x))
        except OSError:
            continue
        old.update(group[:-1])
    return old


def natural_key(path: str):
    """bg2 before bg10 (numbers sorted as numbers)."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", os.path.basename(path).lower())]


_MUSIC_LOCK = threading.Lock()
_REC_LOCK = threading.RLock()     # footage records: one writer at a time (worker + app threads)
_MUSIC_HELD: dict = {}            # channel|folder -> tracks / positions reserved by videos still rendering


def list_files(folder, exts) -> list[str]:
    out = []
    for fo in _split_folders(folder):
        if os.path.isdir(fo):
            for f in sorted(os.listdir(fo)):
                if Path(f).suffix.lower() in exts:
                    out.append(os.path.join(fo, f))
    return out


def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]+', "_", s).strip()
    return s or "video"


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"


COLOR_GRADES = {
    "none": "",
    "warm": "colorbalance=rs=0.04:gs=0.0:bs=-0.05:rm=0.03:bm=-0.03,eq=saturation=1.08",
    "cool": "colorbalance=rs=-0.04:bs=0.05:rm=-0.02:bm=0.03,eq=saturation=1.02",
    "cinematic": "eq=contrast=1.08:saturation=0.92:brightness=-0.02,colorbalance=rs=0.02:bs=0.03:rh=0.02:bh=-0.02,vignette=PI/5",
    "soft": "eq=contrast=0.95:saturation=0.95:brightness=0.02,gblur=sigma=0.6",
}


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- engine

class EtaMeter:
    """Accurate 'time left': speed measured over the last minute (not the slow start), smoothed so it does not jump."""
    def __init__(self, total_sec: float):
        self.total = max(0.001, total_sec)
        self.t0 = time.time()
        self.samples: list[tuple[float, float]] = []
        self.eta_s = None

    def update(self, frac: float) -> dict:
        now = time.time()
        self.samples.append((now, frac))
        while len(self.samples) > 2 and now - self.samples[0][0] > 60:
            self.samples.pop(0)
        el = now - self.t0
        t1, f1 = self.samples[0]
        rate = (frac - f1) / (now - t1) if now - t1 >= 15 and frac > f1 else (frac / el if el > 0 and frac > 0 else 0)
        info = {"done": round(frac * self.total, 1), "total": round(self.total, 1), "elapsed": round(el, 1),
                "speed": round(rate * self.total, 2) if rate else 0, "eta": None, "finish_at": None}
        if rate > 0 and frac > 0.005 and el > 6:
            raw = (1 - frac) / rate
            self.eta_s = raw if self.eta_s is None else self.eta_s + (raw - self.eta_s) * 0.15
            self.eta_s = max(0.0, self.eta_s - 0.0)
            info["eta"] = round(self.eta_s, 1)
            info["finish_at"] = round(now + self.eta_s, 1)
        return info


class FinishClock:
    """21 Nov 2026 ("time haru proper kina dekhaudaina"): after the parts are made, joining them + making the sound
    takes minutes too (3-4 h video: 7-13 min).  'Time left' / 'Ready at' left that out, so 'ready at 11:09' became
    11:21.  The joining time is measured on this PC after every video (data/finish_times.json) and added."""
    DEFAULT_PER_HOUR = 180.0          # seconds of joining + sound per hour of video (measured: 7-13 min for 3.7-4.5 h)
    QC_S = 25.0                       # check of the finished video + thumbnail + footage record

    def __init__(self, app_dir: Path):
        self.path = Path(app_dir) / "data" / "finish_times.json"

    def _rows(self) -> list:
        try:
            r = json.loads(self.path.read_text(encoding="utf-8"))
            return r if isinstance(r, list) else []
        except Exception:
            return []

    def predict(self, video_s: float, busy: bool = False) -> float:
        h = max(0.05, video_s / 3600.0)
        rows = [x for x in self._rows()[-40:] if x.get("h", 0) > 0.2 and x.get("s", 0) > 0]
        same = [x for x in rows if bool(x.get("busy")) == busy]
        use = (same if len(same) >= 4 else rows)[-16:]
        if len(use) >= 4:
            # a fixed part (start, music) + a part per hour, fitted on this PC's last videos
            xs, ys = [x["h"] for x in use], [x["s"] for x in use]
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            vx = sum((x - mx) ** 2 for x in xs)
            if vx > 0.5:
                b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
                a = my - b * mx
                if b > 0 and a > -60:
                    return max(60.0, a + b * h) + self.QC_S
        if use:
            per = sorted(x["s"] / x["h"] for x in use)[len(use) // 2]          # median: one odd video does not move it
        else:
            per = self.DEFAULT_PER_HOUR * (1.5 if busy else 1.0)
        return h * per + self.QC_S

    def record(self, video_s: float, took_s: float, busy: bool = False) -> None:
        if video_s < 600 or took_s <= 0:
            return
        try:
            rows = self._rows()[-79:] + [{"t": round(time.time()), "h": round(video_s / 3600.0, 3), "s": round(took_s, 1),
                                          "busy": bool(busy)}]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            pass


def disk_free(path: str) -> float:
    """free bytes on the drive of path (huge when it cannot be read - never blocks work by mistake)"""
    try:
        p = os.path.abspath(path)
        while p and not os.path.exists(p):
            p = os.path.dirname(p)
        return float(shutil.disk_usage(p or ".").free)
    except Exception:
        return 1e15


class Engine:
    STALL_S = 180.0                # a render part with no progress for this long is stopped and made again
    DISK_STOP = 4e9                # 1 Dec 2026: a render stops when its drive has less than this free (never full)

    def check_disk(self, project, adur: float, workdir: str, out_path: str) -> None:
        """1 Dec 2026 (C: filled up to 0 bytes - PC, Arjun Software and every app froze, settings were lost):
        before a video is made there must be room for its parts AND the finished video, plus a safety margin.
        Not enough -> the video stops at once with a clear message, nothing is filled up."""
        rs = project.render
        bps = max(4e5, float(rs.width) * float(rs.height) * float(rs.fps) * 0.062)   # ~1.4 MB/s at 1280x720 24 fps
        parts_need = bps * float(adur) * 1.1
        out_need = bps * float(adur) * 1.05
        margin = 8e9
        wd, od = os.path.splitdrive(os.path.abspath(workdir))[0].upper(), \
            os.path.splitdrive(os.path.abspath(out_path))[0].upper()
        if wd == od:
            need, free = parts_need + out_need + margin, disk_free(workdir)
            if free < need:
                raise RuntimeError(f"Not enough space on {wd or 'the drive'}: this video needs about {need / 1e9:.0f} GB "
                                   f"(parts + finished video), only {free / 1e9:.0f} GB free. Free some space first "
                                   "(disk ma thau chhaina - pahila thau khali gara).")
        else:
            for d_, n_, what in ((workdir, parts_need + margin, "the parts"), (out_path, out_need + margin, "the video")):
                free = disk_free(d_)
                if free < n_:
                    dr = os.path.splitdrive(os.path.abspath(d_))[0]
                    raise RuntimeError(f"Not enough space on {dr}: {what} need about {n_ / 1e9:.0f} GB, only "
                                       f"{free / 1e9:.0f} GB free. Free some space first (disk ma thau chhaina).")

    def _space_for_copy(self, project, video: str, adur: float, out_path: str) -> None:
        """15 Dec 2026 (C: went from 100+ GB to 2 MB, all 18 videos failed): a finished video is first copied into
        its job folder in pieces (kept so a Resume reuses them), and the space check came only AFTER that copy.
        Every failed video left its 2.5-5.5 GB copy behind, so each next one had less room -> all failed, the disk
        filled up.  Now the room for the copy + the parts + the finished video is checked BEFORE the copy."""
        jd = getattr(self, "job_dir", None) or tempfile.gettempdir()
        if os.path.exists(os.path.join(jd, "src", "src.txt")):
            return                                   # already copied before (a Resume) - nothing new is written
        try:
            src_need = os.path.getsize(video) * 1.02
        except OSError:
            return
        rs = project.render
        bps = max(4e5, float(rs.width) * float(rs.height) * float(rs.fps) * 0.062)
        need = src_need + bps * float(adur) * 1.1 + 8e9
        if os.path.splitdrive(os.path.abspath(jd))[0].upper() == os.path.splitdrive(os.path.abspath(out_path))[0].upper():
            need += bps * float(adur) * 1.05
        free = disk_free(jd)
        if free < need:
            dr = os.path.splitdrive(os.path.abspath(jd))[0] or "the drive"
            raise RuntimeError(f"Not enough space on {dr}: this video needs about {need / 1e9:.0f} GB (a copy of the video "
                               f"+ parts + finished video), only {free / 1e9:.0f} GB free. Nothing was copied. Free some "
                               "space first (disk ma thau chhaina - pahila thau khali gara).")

    def sweep_leftovers(self) -> None:
        """1 Dec 2026: tries of parts that were never used (part03.r<pid>_<try>.mp4 of an earlier run - only a
        finished, checked try is ever renamed to part03.mp4) are deleted when the engine starts.  Up to 30 Nov they
        were never deleted: 155 GB in cache\\jobs filled C:."""
        root = self.app_dir / "cache" / "jobs"
        if not root.is_dir():
            return
        me = f".r{os.getpid()}_"
        n, size = 0, 0
        for f in root.rglob("part*.r*_*.mp4"):
            try:
                if me in f.name or not re.search(r"\.r\d+_\d+\.mp4$", f.name):
                    continue
                sz = f.stat().st_size
                f.unlink()
                n += 1
                size += sz
            except OSError:
                pass
        if n:
            self.log(f"cleaned: {n} unused render tries deleted ({size / 1e9:.1f} GB freed)")
    def __init__(self, app_dir: Optional[Path] = None,
                 log: Callable[[str], None] = print,
                 progress: Callable[[str, float, str], None] = lambda stage, frac, eta: None):
        self.app_dir = Path(app_dir) if app_dir else Path(__file__).resolve().parent
        self.ffmpeg = find_tool("ffmpeg", self.app_dir)
        self.ffprobe = find_tool("ffprobe", self.app_dir)
        if not self.ffmpeg or not self.ffprobe:
            raise ToolsMissing("ffmpeg / ffprobe not found. Put ffmpeg.exe and ffprobe.exe in the app's bin folder "
                               "or install ffmpeg on PATH.")
        self.log = log
        self.progress = progress
        self._stop = threading.Event()
        self._proc: Optional[subprocess.Popen] = None
        self._dur_cache: dict[str, float] = {}
        self._video_seed: Optional[int] = None
        self._last_combo: list = []
        self.recipe: dict = {}
        self.live: dict = {}                   # exact progress numbers of the running step (EtaMeter)
        self._remember_lib = False             # True while a real video is made (previews do not use up looks)
        self._lib_pick: dict = {}              # (kind, video seed) -> chosen look / effects (same for every part)
        self._preview_still = False            # one-frame preview: a moving watermark is shown in the middle
        self.channel = "default"               # set by the app before each video (template / channel name)
        self.low_priority = False
        self.live_frame: Optional[str] = None   # path of a jpg updated during render
        self.fast_graph = True                  # speed: lighter filter graph (same picture); False = the old one (A/B test)
        self.gpu_render = True                  # GPU render (OpenCL) when the card passes the self-test
        self._gspec = None                      # GPU: the steps of the chain being built (None = not recording)
        self.gpu_note = ""

    _cuda_ok: Optional[bool] = None

    def _cuda_decode_ok(self) -> bool:
        if Engine._cuda_ok is None:
            try:
                p = subprocess.run([self.ffmpeg, "-hide_banner", "-hwaccels"], timeout=20, **_popen_kwargs())
                Engine._cuda_ok = "cuda" in (p.stdout or "")
            except Exception:
                Engine._cuda_ok = False
        return bool(Engine._cuda_ok)

    # ---- control
    def stop(self):
        self._stop.set()
        p = self._proc
        if p and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass

    def reset(self):
        self._stop.clear()
        self._force_speed = None
        self._chapter_seed = None
        self._chapter_seeds = []
        self._prev_fx, self._prev_tone = [], None
        self._new_round = set()
        self._round_keep = {}

    def _ls(self) -> int:
        """Seed for colour + effects: the chapter's own seed when the look changes inside the video."""
        cs = getattr(self, "_chapter_seed", None)
        return cs if cs is not None else (self._video_seed or 0)

    def _seed_set(self) -> set:
        return {self._video_seed, *getattr(self, "_chapter_seeds", [])}

    def _step(self, name: str) -> None:
        """Tell the app which step of the video is running (footage / colour / effects / render / finish)."""
        if self._remember_lib:
            self.live = {}
            self.progress(name, 0.0, "")

    def _check(self):
        if self._stop.is_set():
            raise Cancelled()

    _DUR_DISK: dict = {}
    _DUR_DIRTY = [0.0, False]

    def duration(self, path: str) -> float:
        """Length of a file - read once ever: kept in data\\durations.json (path + size + date), so a folder of
        thousands of clips is never probed again after the first time."""
        if path in self._dur_cache:
            return self._dur_cache[path]
        try:
            st_ = os.stat(path)
            key = f"{os.path.abspath(path)}|{st_.st_size}|{int(st_.st_mtime)}"
        except OSError:
            key = None
        disk = Engine._DUR_DISK
        if key and not disk:
            try:
                disk.update(json.loads((self.app_dir / "data" / "durations.json").read_text(encoding="utf-8")))
            except Exception:
                disk["_"] = 0
        if key and key in disk:
            self._dur_cache[path] = float(disk[key])
            return self._dur_cache[path]
        try:
            self._dur_cache[path] = media_duration(self.ffprobe, path)
        except Exception:
            self._dur_cache[path] = 0.0
        if key and self._dur_cache[path] > 0:
            disk[key] = round(self._dur_cache[path], 3)
            Engine._DUR_DIRTY[1] = True
            if time.time() - Engine._DUR_DIRTY[0] > 5:            # saved at most every 5 s (thousands of clips: fast)
                self._dur_save()
        return self._dur_cache[path]

    def _dur_save(self):
        Engine._DUR_DIRTY[0], Engine._DUR_DIRTY[1] = time.time(), False
        try:
            p = self.app_dir / "data" / "durations.json"
            p.parent.mkdir(exist_ok=True)
            tmp = p.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(Engine._DUR_DISK), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            pass

    # ---- ffmpeg runner with progress
    _FF_VER: dict = {}

    def _ff_version(self) -> tuple:
        v = Engine._FF_VER.get(self.ffmpeg)
        if v is None:
            v = (6, 0)
            try:
                o = subprocess.run([self.ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True, timeout=20,
                                   **({"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {})).stdout
                m = re.search(r"ffmpeg version n?(\d+)\.(\d+)", o or "")
                if m:
                    v = (int(m.group(1)), int(m.group(2)))
                elif re.search(r"ffmpeg version (N-|git-|\d{4}-\d\d-\d\d)", o or ""):
                    v = (99, 0)                      # nightly / git build = newest syntax
            except Exception:
                pass
            Engine._FF_VER[self.ffmpeg] = v
        return v

    def _fit_cmd(self, cmd: list[str]) -> list[str]:
        """Windows refuses a command line longer than 32,767 characters (WinError 206) - a long look (moving logos,
        many effects) can pass that. Then the filter graph goes into a small script file instead of the command line."""
        try:
            if len(subprocess.list2cmdline(cmd)) < 30000 or "-filter_complex" not in cmd:
                return cmd
            i = cmd.index("-filter_complex")
            fc = cmd[i + 1]
            d = self.app_dir / "cache" / "fc_scripts"
            d.mkdir(parents=True, exist_ok=True)
            now = time.time()
            for old in d.glob("*.txt"):
                try:
                    if now - old.stat().st_mtime > 2 * 86400:
                        old.unlink()
                except OSError:
                    pass
            f = d / f"fc_{hashlib.sha1(fc.encode('utf-8')).hexdigest()[:16]}.txt"
            if not f.exists():
                f.write_text(fc, encoding="utf-8")
            opt = "-/filter_complex" if self._ff_version() >= (7, 1) else "-filter_complex_script"
            out = cmd[:i] + [opt, str(f)] + cmd[i + 2:]
            self.log(f"long filter graph ({len(fc):,} chars) -> passed as a script file")
            return out
        except Exception as e:
            self.log(f"filter script fallback failed: {e}")
            return cmd

    def _logo_tag_of(self, project) -> str:
        """24 Nov 2026: a video made WITH logos is marked (comment=arjun_logo:<channel>) - Caption Maker and the other
        Arjun apps then put no 2nd logo on it (logo_kit.py).  '' = no logo in this video."""
        try:
            on = [o for o in (project.overlays or []) if o.enabled and ((o.kind == "image" and o.path and os.path.exists(o.path))
                                                                           or (o.kind != "image" and (o.text or "").strip()))]
            return (self.channel or "ambient") if on else ""
        except Exception:
            return ""

    def _run(self, args: list[str], total_sec: float, stage: str, eta_add: float = 0.0) -> None:
        self._check()
        tg = getattr(self, "_logo_tag", "") if stage in ("final", "render") else ""
        if tg and "-movflags" in args and not any(str(a).startswith("comment=arjun_logo:") for a in args):
            i_ = args.index("-movflags")                  # right before the finished file's own options
            args = args[:i_] + ["-metadata", f"comment=arjun_logo:{tg}"] + args[i_:]
        tot = share.threads_total() if share else (os.cpu_count() or 4)
        if getattr(self, "light_mode", False):
            tot = max(2, tot // 2)
        nthr = str(max(2, tot))
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-stats_period", "0.5",
               "-progress", "pipe:1", "-filter_threads", nthr, "-filter_complex_threads", nthr, "-threads", nthr] + args
        kw = _popen_kwargs()
        if os.name == "nt" and (getattr(self, "low_priority", False) or getattr(self, "light_mode", False) or (share and share.flags())):
            kw["creationflags"] = kw.get("creationflags", 0) | 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
        self._proc = subprocess.Popen(self._fit_cmd(cmd), **kw)
        if share:
            share.started(self._proc.pid)
        start = time.time()
        err_tail: list[str] = []

        def read_err():
            try:
                for line in self._proc.stderr:  # type: ignore
                    line = line.strip()
                    if line:
                        err_tail.append(line)
                        if len(err_tail) > 40:
                            del err_tail[0]
            except Exception:
                pass

        t = threading.Thread(target=read_err, daemon=True)
        t.start()
        out_t = 0.0
        meter = EtaMeter(total_sec)
        try:
            for line in self._proc.stdout:  # type: ignore
                if self._stop.is_set():
                    self._proc.kill()
                    raise Cancelled()
                line = line.strip()
                if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                    try:
                        out_t = int(line.split("=", 1)[1]) / 1_000_000.0
                    except ValueError:
                        pass
                elif line.startswith("out_time="):
                    m = re.match(r"out_time=(\d+):(\d+):(\d+(?:\.\d+)?)", line)
                    if m:
                        out_t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                if total_sec > 0 and out_t > 0:
                    frac = min(0.999, out_t / total_sec)
                    self.live = meter.update(frac)
                    if eta_add and self.live.get("eta") is not None:          # what still comes after this step
                        self.live["eta"] = round(self.live["eta"] + eta_add, 1)
                        self.live["finish_at"] = round(time.time() + self.live["eta"], 1)
                    if stage == "final":
                        self.live["finishing"] = 1
                        fe = getattr(self, "_fin_end", None)
                        if self.live.get("eta") is None and fe:        # first seconds: the planned joining time counts down
                            self.live["eta"] = round(max(eta_add, fe - time.time()), 1)
                            self.live["finish_at"] = round(time.time() + self.live["eta"], 1)
                        self.live["t0"] = getattr(self, "_fin_t0", None) or self.live.get("t0")
                    eta = self.live["eta"]
                    self.progress(stage, frac, fmt_time(eta) if eta else "")
        finally:
            rc = self._proc.wait()
            if share:
                share.ended(self._proc.pid)
            t.join(timeout=2)
            self._proc = None
            self._last_err = list(err_tail)
        if self._stop.is_set():
            raise Cancelled()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed ({stage}):\n" + "\n".join(err_tail[-12:]))
        self.progress(stage, 1.0, "")

    # ---- plan the loop
    def plan_loop(self, footage: list[str], rs: RenderSettings, seed: Optional[int] = None) -> list[dict]:
        """Returns list of segments: {path, start, length, is_image, motion_dir}."""
        rng = random.Random(seed)
        usable = []
        for f in footage:
            is_img = Path(f).suffix.lower() in IMAGE_EXT
            d = 0.0 if is_img else self.duration(f)
            if not is_img and d < max(2.0, rs.crossfade * 2 + 0.5):
                self.log(f"skip (too short): {os.path.basename(f)}")
                continue
            usable.append((f, is_img, d))
        if not usable:
            raise RuntimeError("No usable footage found (clips must be longer than 2x crossfade).")

        L = max(rs.crossfade * 2 + 0.5, float(rs.clip_seconds))
        D = float(rs.crossfade)
        target = max(rs.loop_minutes * 60.0, L * 2)
        segs: list[dict] = []
        order = usable[:]
        rng.shuffle(order)
        total = 0.0
        i = 0
        dirs = ["lr", "rl", "ud", "du", "in", "out"]
        while total < target or len(segs) < 2:
            if i >= len(order):
                # reshuffle but avoid immediate repeat
                last = order[-1]
                rng.shuffle(order)
                if len(order) > 1 and order[0] == last:
                    order.append(order.pop(0))
                i = 0
            f, is_img, d = order[i]
            i += 1
            if is_img:
                length = L
                start = 0.0
            else:
                length = min(L, d)
                room = d - length
                start = rng.uniform(0, room) if (rs.random_start and room > 0.2) else 0.0
            segs.append({"path": f, "start": start, "length": length, "is_image": is_img,
                         "motion_dir": rng.choice(dirs)})
            total += length - D
        # seamless loop: first segment starts D seconds in, and the first clip is appended again at the end
        first = dict(segs[0])
        segs[0]["start"] = first["start"] + D
        segs[0]["length"] = max(D * 2 + 0.2, first["length"] - D)
        tail = dict(first)
        segs.append(tail)
        return segs

    def _motion_filter(self, seg: dict, rs: RenderSettings) -> str:
        W, H, F = rs.width, rs.height, rs.fps
        S = seg["length"]
        k = max(0.0, min(30.0, rs.motion_strength)) / 100.0
        base = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
        if rs.motion == "none" or k <= 0:
            return base
        if rs.motion == "zoom":
            # zoompan is CPU heavy but gives a true slow zoom
            frames = int(S * F)
            d = seg["motion_dir"]
            if d in ("in", "lr", "ud"):
                z = f"min(1+{k}*on/{frames},{1+k})"
            else:
                z = f"max({1+k}-{k}*on/{frames},1)"
            return (f"scale={int(W*1.0)}:{int(H*1.0)}:force_original_aspect_ratio=increase,crop={W}:{H},"
                    f"zoompan=z='{z}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={F},setsar=1")
        # pan (cheap): scale slightly larger, then move the crop window linearly
        sw, sh = int(W * (1 + k)) // 2 * 2, int(H * (1 + k)) // 2 * 2
        d = seg["motion_dir"]
        prog = f"min(1,t/{S:.3f})"
        if d in ("lr", "in"):
            x, y = f"(iw-ow)*{prog}", "(ih-oh)/2"
        elif d in ("rl", "out"):
            x, y = f"(iw-ow)*(1-{prog})", "(ih-oh)/2"
        elif d == "ud":
            x, y = "(iw-ow)/2", f"(ih-oh)*{prog}"
        else:
            x, y = "(iw-ow)/2", f"(ih-oh)*(1-{prog})"
        return (f"scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
                f"crop={W}:{H}:x='{x}':y='{y}',setsar=1")

    @staticmethod
    def _pos_expr(position: str, mx: int, my: int, w: str, h: str, W: str, H: str,
                  x_pct: float = 50.0, y_pct: float = 50.0) -> tuple[str, str]:
        if (position or "").lower() == "custom":
            return f"{W}*{x_pct/100:.4f}-{w}/2", f"{H}*{y_pct/100:.4f}-{h}/2"
        px = {"left": f"{mx}", "center": f"({W}-{w})/2", "right": f"{W}-{w}-{mx}"}
        py = {"top": f"{my}", "middle": f"({H}-{h})/2", "bottom": f"{H}-{h}-{my}"}
        pos = (position or "top-right").lower()
        col = "right" if "right" in pos else "left" if "left" in pos else "center"
        row = "top" if "top" in pos else "bottom" if "bottom" in pos else "middle"
        if pos in ("center", "middle"):
            col, row = "center", "middle"
        return px[col], py[row]

    @staticmethod
    def _corner_of(ov) -> str:
        pos = (ov.position or "").lower()
        if pos == "custom":
            return ("top" if ov.y_pct < 50 else "bottom") + "-" + ("left" if ov.x_pct < 50 else "right")
        row = "top" if "top" in pos else "bottom" if "bottom" in pos else ""
        col = "left" if "left" in pos else "right" if "right" in pos else ""
        return f"{row}-{col}" if row and col else ""

    def _drift_expr(self, project: Project, ov, k: int, wv: str, hv: str, Wv: str, Hv: str, tv: str) -> tuple[str, str, str]:
        """x, y and enable expressions for a moving watermark.  Same for every part of a video (absolute time)."""
        used = {self._corner_of(o) for o in project.overlays if o.enabled and o is not ov and (o.motion or "none") == "none"}
        corners = [c for c in ("top-left", "top-right", "bottom-left", "bottom-right") if c not in used] or \
                  ["top-left", "top-right", "bottom-left", "bottom-right"]
        opposite = {"top-left": "bottom-right", "bottom-right": "top-left", "top-right": "bottom-left", "bottom-left": "top-right"}
        pos = {"top-left": (f"-{wv}", f"-{hv}"), "top-right": (Wv, f"-{hv}"),
               "bottom-left": (f"-{wv}", Hv), "bottom-right": (Wv, Hv)}
        cx, cy = f"(({Wv}-{wv})/2)", f"(({Hv}-{hv})/2)"
        r = random.Random((self._video_seed or 0) ^ (0xD41F + 97 * k))
        T = f"({tv}+{float(getattr(self, '_effect_offset', 0.0) or 0.0):.3f})"
        t = max(20.0, float(ov.drift_first_min) * 60 * r.uniform(0.7, 1.3))
        vdur = float(getattr(self, "_video_dur", 0.0) or 0.0)
        short = vdur > 0 and t + float(ov.drift_seconds) * 0.8 > vdur * 0.9
        if short:                                   # video shorter than the first wait: cross early, at least once
            t = max(3.0, vdur * r.uniform(0.15, 0.3))
        gmin, gmax = sorted((max(0.5, float(ov.drift_gap_min)), max(0.5, float(ov.drift_gap_max))))
        xs, ys, ens = [], [], []
        # every crossing is different (like moving it by hand in Filmora): own entry side + point, exit on the
        # far side at another point, own speed and a gentle curve -> never the same path or time in two videos
        sides = ("left", "right", "top", "bottom")
        far = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}

        def edge(sd, f):
            if sd == "left":
                return f"-{wv}", f"(({Hv}-{hv})*{f:.3f})"
            if sd == "right":
                return Wv, f"(({Hv}-{hv})*{f:.3f})"
            if sd == "top":
                return f"(({Wv}-{wv})*{f:.3f})", f"-{hv}"
            return f"(({Wv}-{wv})*{f:.3f})", Hv
        last_side = None
        wins = []
        while t < 6 * 3600 and len(ens) < 60:
            d = max(20.0, float(ov.drift_seconds) * r.uniform(0.75, 1.3))
            if short:
                d = min(d, max(20.0, vdur * 0.6))
            sa = r.choice([x for x in sides if x != last_side])
            last_side = sa
            sb = far[sa] if r.random() < 0.7 else r.choice([x for x in sides if x not in (sa, far[sa])])
            (ax, ay), (bx, by) = edge(sa, r.uniform(0.08, 0.92)), edge(sb, r.uniform(0.08, 0.92))
            bend = r.uniform(-0.35, 0.55) if sb == far[sa] else r.uniform(0.35, 0.7)
            pl = f"(({T}-{t:.2f})/{d:.2f})"
            pp = f"(0.85*{pl}+0.15*{pl}*{pl}*(3-2*{pl}))"     # soft start / soft end, like hand-set keyframes
            wins.append((round(t, 2), round(d, 2), sa, sb))
            xs.append((t, d, f"(({ax})+(({bx})-({ax}))*{pp}+({cx}-(({ax})+({bx}))/2)*{bend:.3f}*sin(PI*{pp}))"))
            ys.append((t, d, f"(({ay})+(({by})-({ay}))*{pp}+({cy}-(({ay})+({by}))/2)*{bend:.3f}*sin(PI*{pp}))"))
            ens.append(f"between({T},{t:.2f},{t + d:.2f})")
            t += d + r.uniform(gmin, gmax) * 60

        self.__dict__.setdefault("_drift_win", {})[k] = wins

        def nest(items):
            e = "-10000"
            for (st, d, ex) in reversed(items):
                e = f"if(between({T},{st:.2f},{st + d:.2f}),{ex},{e})"
            return e
        return nest(xs), nest(ys), "+".join(ens) or "0"

    def _logo_still(self, path: str, w: int, h: int, op: float) -> Optional[str]:
        """Logo picture made ONCE at its final size with its opacity inside (cache/logo_*.png).  The render reads
        that small ready picture instead of scaling + fading the big original on every frame: same picture, a lot
        less work on long videos.  (Plain -loop 1 input - the loop filter lost the logo after ~30 s with some
        ffmpeg builds.)"""
        try:
            from PIL import Image
            cdir = self.app_dir / "cache"
            cdir.mkdir(exist_ok=True)
            st_ = os.stat(path)
            key = f"{os.path.abspath(path)}|{st_.st_mtime}|{st_.st_size}|{w}|{h}|{op:.3f}"
            out = cdir / f"logo_{zlib.crc32(key.encode('utf-8')) & 0xFFFFFFFF:08x}.png"
            if not out.exists():
                with Image.open(path) as im:
                    b_ = im.convert("RGBA").resize((max(1, int(w)), max(1, int(h))), Image.LANCZOS)
                if op < 0.999:
                    b_.putalpha(b_.getchannel("A").point(lambda v: int(v * op + 0.5)))
                tmp = out.with_suffix(".tmp.png")
                b_.save(tmp)
                os.replace(tmp, out)
            return str(out)
        except Exception:
            return None

    @staticmethod
    def _logo_h(path: str, lw: int) -> int:
        try:
            from PIL import Image
            with Image.open(path) as im:
                iw, ih = im.size
            return max(2, int(round(lw * ih / max(1, iw))))
        except Exception:
            return lw

    def _smooth_drift_logo(self, project: Project, ov, k: int, idx: int, cur: str, lw: int, op: float,
                           W: int, H: int, F: int, filters: list, args: Optional[list] = None) -> None:
        """Moving watermark with sub-pixel motion: ffmpeg places overlays on whole (even) pixels, so a slow logo
        steps 2 px every few frames and looks jerky.  The logo is drawn 4x big inside a small clear box at the
        fractional offset, the box is shrunk back (area average) and placed on the even pixel -> silky motion."""
        S = 4 if W >= 1280 else 8         # 1080p: 1/4 px steps are already invisible; small previews: 1/8
        lh = self._logo_h(ov.path, lw)
        lw2, lh2 = lw + 2, lh + 2
        dx, dy, en = self._drift_expr(project, ov, k, str(lw), str(lh), str(W), str(H), "t")
        fx, fy = f"({dx})", f"({dy})"
        # the big logo is made once (not scaled again on every frame -> no extra render time)
        big = self._logo_still(ov.path, lw * S, lh * S, op)
        if big and args and args[-1] == ov.path:
            args[-1] = big
            filters.append(f"[{idx}:v]format=rgba[lgb{k}]")
        else:
            filters.append(f"[{idx}:v]scale={lw * S}:{lh * S}:flags=lanczos,format=rgba,colorchannelmixer=aa={op:.3f}[lgb{k}]")
        filters.append(f"color=c=black@0.0:s={lw2 * S}x{lh2 * S}:r={F},format=rgba[lgc{k}]")
        filters.append(f"[lgc{k}][lgb{k}]overlay=x='floor({S}*({fx}-2*floor({fx}/2)))':y='floor({S}*({fy}-2*floor({fy}/2)))':"
                       f"eval=frame:format=rgb:enable='{en}',scale={lw2}:{lh2}:flags=area,format=rgba[lgs{k}]")
        filters.append(f"[{cur}][lgs{k}]overlay=x='2*floor({fx}/2)':y='2*floor({fy}/2)':enable='{en}':eval=frame:"
                       f"shortest=1:format=auto,format=yuv420p[vo{k}]")

    def _hop_expr(self, project: Project, ov, k: int, wv: str, hv: str, Wv: str, Hv: str, tv: str) -> tuple[str, str]:
        """Watermark that jumps to another free place every few minutes (like moving it per clip in Filmora)."""
        used = {self._corner_of(o) for o in project.overlays if o.enabled and o is not ov and (o.motion or "none") == "none"}
        mx, my = int(ov.margin_x), int(ov.margin_y)
        slots = {"top-left": (f"{mx}", f"{my}"), "top-right": (f"{Wv}-{wv}-{mx}", f"{my}"),
                 "bottom-left": (f"{mx}", f"{Hv}-{hv}-{my}"), "bottom-right": (f"{Wv}-{wv}-{mx}", f"{Hv}-{hv}-{my}"),
                 "center": (f"({Wv}-{wv})/2", f"({Hv}-{hv})/2"),
                 "mid-right": (f"{Wv}-{wv}-{mx}", f"({Hv}-{hv})/2"), "mid-left": (f"{mx}", f"({Hv}-{hv})/2")}
        names = [n for n in slots if n not in used]
        r = random.Random((self._video_seed or 0) ^ (0x40B + 31 * k))
        r.shuffle(names)
        n = len(names)
        I0 = float(getattr(ov, "hop_min", 0.0) or 0.0)
        if I0 <= 0:
            return slots[names[0]]               # one free place, different on every video
        step = next((s_ for s_ in (3, 2, 1) if math.gcd(s_, n) == 1), 1)
        T = f"({tv}+{float(getattr(self, '_effect_offset', 0.0) or 0.0):.3f})"
        I = max(20.0, I0 * 60)
        idx = f"mod(floor({T}/{I:.2f})*{step},{n})"
        self._hop_info = (I, step, float(getattr(self, '_effect_offset', 0.0) or 0.0), [slots[nm] for nm in names])

        def pick(j):
            e = slots[names[-1]][j]
            for i_ in range(n - 2, -1, -1):
                e = f"if(eq({idx},{i_}),{slots[names[i_]][j]},{e})"
            return e
        return pick(0), pick(1)

    def _make_frame_png(self, W: int, H: int, b: int, r: int, color: str) -> str:
        """One PNG: frame colour outside a rounded inner rectangle, transparent inside."""
        r = max(0, min(r, (min(W, H) - 2 * b) // 2))
        cache_dir = self.app_dir / "cache"
        cache_dir.mkdir(exist_ok=True)
        out = cache_dir / f"frame_{W}x{H}_b{b}_r{r}_{color.lstrip('#')}.png"
        if out.exists():
            return str(out)
        R, G, B = _hex_rgb(color)
        x0, y0, x1, y1 = b, b, W - b, H - b
        cx0, cy0, cx1, cy1 = x0 + r, y0 + r, x1 - r, y1 - r
        outside = f"lt(X,{x0})+gte(X,{x1})+lt(Y,{y0})+gte(Y,{y1})"
        corners = (f"(lt(X,{cx0})*lt(Y,{cy0})*gt(hypot(X-{cx0},Y-{cy0}),{r}))+"
                   f"(gte(X,{cx1})*lt(Y,{cy0})*gt(hypot(X-{cx1},Y-{cy0}),{r}))+"
                   f"(lt(X,{cx0})*gte(Y,{cy1})*gt(hypot(X-{cx0},Y-{cy1}),{r}))+"
                   f"(gte(X,{cx1})*gte(Y,{cy1})*gt(hypot(X-{cx1},Y-{cy1}),{r}))")
        a = f"if({outside},255,if({corners},255,0))"
        vf = f"format=rgba,geq=r='{R}':g='{G}':b='{B}':a='{a}'"
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi",
               "-i", f"color=c=black:s={W}x{H}:r=1", "-frames:v", "1", "-vf", vf, "-pix_fmt", "rgba", str(out)]
        p = subprocess.run(cmd, **_popen_kwargs())
        if p.returncode != 0 or not out.exists():
            raise RuntimeError("could not build frame image: " + p.stderr.strip()[:300])
        return str(out)

    # ---- shared finishing chain: colour grade -> effect layers -> frame -> logos
    def _post_chain(self, project: Project, args: list[str], filters: list[str], cur: str, idx: int) -> tuple[str, int]:
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        style = (rs.look_style or "library") if rs.look_random else "off"
        self._author_done = False
        self._au_still = None                    # the photo clip when it does not move (the spectrum goes under it)
        self._author_top = bool(getattr(project.render, "author_top", False)) and self._author_on(project)
        self._author_defer = self._author_on(project) and not self._author_top
        self._recipe_rest = []
        self._mix_kind = None
        self._mix_br = None
        if self._bw(project):                    # black & white chosen: always the B&W looks / sets
            style = "mix"
        if style == "mix":                       # every video a different colour SOURCE, chosen fairly per channel
            self._mix_kind = self._mix_pick(project)
            style = {"lib": "library", "lut": "lut", "rec": "filmora"}.get(self._mix_kind, "library")
        _lk = self._look_lock(project) if style != "off" and not self._bw(project) else ""
        if _lk:                                  # 🔒 channel colour lock / 🎨 picked for this video: the same look
            was_mix = bool(self._mix_kind)
            style = "lut" if _lk.startswith("lut:") else "filmora" if _lk.startswith("rec:") else "library"
            self._mix_kind = "rec" if (style == "filmora" and was_mix) else None   # mix channel: its effects stay
        simple = style in ("simple", "library", "filmora", "lut")
        grade = "" if simple else COLOR_GRADES.get(rs.color_grade, "")
        if grade:
            filters.append(f"[{cur}]{grade}[vg]")
            cur = "vg"

        # colour filter (LUT) pool: one per video, random strength
        pool_f = [] if simple else [f for f in project.filters if f.enabled and os.path.exists(f.path)]
        if pool_f:
            fr_ = random.Random((self._video_seed or 0) ^ 0x1017)
            if fr_.random() < max(0.0, min(1.0, project.filter_chance)):
                cf = fr_.choice(pool_f)
                st = fr_.uniform(min(cf.strength_min, cf.strength_max), max(cf.strength_min, cf.strength_max)) / 100.0
                st = max(0.0, min(0.75 if rs.safe_mode else 1.0, st))
                cube = self.cube_with_strength(cf.path, st)
                if st < 0.06:
                    cube = None
                    self.log("filter strength under 6% -> skipped (invisible)")
                if cube:
                    ip = "nearest" if rs.lut_fast else "trilinear"
                    filters.append(f"[{cur}]lut3d=file='{_ff_escape_path(cube)}':interp={ip},format=yuv420p[vlut]")
                else:
                    ext = Path(cf.path).suffix.lower()
                    if ext in IMAGE_EXT:
                        args += ["-i", cf.path]
                        filters.append(f"[{cur}]split[fa][fb]")
                        filters.append(f"[{idx}:v]format=rgb48le[hald]")
                        filters.append(f"[fb][hald]haldclut=interp=trilinear,format=yuv420p[fg]")
                        idx += 1
                    else:
                        filters.append(f"[{cur}]split[fa][fb]")
                        filters.append(f"[fb]lut3d=file='{_ff_escape_path(cf.path)}':interp=trilinear,format=yuv420p[fg]")
                    filters.append(f"[fa][fg]blend=all_mode=normal:all_opacity={st:.3f},format=yuv420p[vlut]")
                cur = "vlut"
                self.log(f"filter: {cf.name or os.path.basename(cf.path)} {st*100:.0f}%")
                self.recipe["filter"] = f"{cf.name or os.path.basename(cf.path)} {st*100:.0f}%"

        # black layer at N % over the footage (like a 'Black' track with low opacity in Filmora)
        dp = max(0.0, min(100.0, float(getattr(rs, "dim_pct", 0.0) or 0.0)))     # up to 100 % (20 Oct 2026)
        manual = not getattr(rs, "dim_auto", True) and dp > 0
        if self._mix_kind and getattr(rs, "dim_auto", True):
            dp = self._auto_dim()
            if self._tone(project) == "bright":
                dp = 0.0                             # bright looks: no black layer on top (it only made them dull)
        if style == "filmora" and not manual:
            dp = 0                                   # the Filmora recipe brings its own black layer (Auto only -
            #                                          a black % Arjun set by hand is always applied, 20 Oct 2026)
        if dp > 0:
            k_ = 1.0 - dp / 100.0
            filters.append(f"[{cur}]lutyuv=y='16+(val-16)*{k_:.4f}':u='128+(val-128)*{k_:.4f}':v='128+(val-128)*{k_:.4f}'[vdim]")
            self._gs("dim", len(filters) - 1, len(filters), k=k_)
            cur = "vdim"
            self.recipe["darken"] = f"{dp:.0f}%"
        # look randomizer
        if style == "filmora":
            cur, idx = self._filmora_recipe(project, args, filters, cur, idx)
        elif simple:
            if style == "library":
                cur = self._library_look(project, filters, cur, all_tones=bool(self._mix_kind))
            elif style == "lut":
                cur = self._lut_look(project, filters, cur)
            cur = self._simple_look(rs, filters, cur, W, H, small=(style in ("library", "lut")))
        elif rs.look_random:
            lr = random.Random((self._video_seed or 0) ^ 0x5EED)
            if rs.safe_mode:
                rs = RenderSettings(**asdict(rs))
                rs.tint_min, rs.tint_max = min(rs.tint_min, 15.0), min(rs.tint_max, 15.0)
                rs.crop_random, rs.grain, rs.vignette = min(rs.crop_random, 4.0), min(rs.grain, 5.0), min(rs.vignette, 0.5)
                rs.hue_jitter, rs.sat_jitter, rs.contrast_jitter = min(rs.hue_jitter, 4.0), min(rs.sat_jitter, 0.08), min(rs.contrast_jitter, 0.05)
            steps = []
            if rs.flip_random and lr.random() < 0.5:
                steps.append("hflip")
                self.recipe["flip"] = True
            cp = max(0.0, min(15.0, float(rs.crop_random)))
            if cp > 0:
                z = 1 + lr.uniform(0.3, 1.0) * cp / 100.0
                cw, ch = int(W / z) // 2 * 2, int(H / z) // 2 * 2
                ox, oy = lr.randint(0, W - cw), lr.randint(0, H - ch)
                steps.append(f"crop={cw}:{ch}:{ox}:{oy},scale={W}:{H}")
            hue = lr.uniform(-rs.hue_jitter, rs.hue_jitter)
            sat = 1 + lr.uniform(-rs.sat_jitter, rs.sat_jitter)
            con = 1 + lr.uniform(-rs.contrast_jitter, rs.contrast_jitter)
            steps.append(f"hue=h={hue:.2f}:s={sat:.3f}")
            self.recipe["look"] = f"hue {hue:+.1f}° · sat {sat:.2f} · contrast {con:.2f}"
            steps.append(f"eq=contrast={con:.3f}")
            vg = min(rs.vignette or 0, 0.2) if self._tone(project) == "bright" else rs.vignette
            if vg and vg > 0:
                ang = 0.15 + 0.35 * max(0.0, min(1.0, vg)) * lr.uniform(0.6, 1.0)
                steps.append(f"vignette=angle={ang:.3f}")
            if rs.grain and rs.grain > 0:
                g = int(max(1, min(40, rs.grain * lr.uniform(0.6, 1.2))))
                steps.append(f"noise=alls={g}:allf=t")
            filters.append(f"[{cur}]{','.join(steps)},format=yuv420p[vr]")
            cur = "vr"
            cols = [c for c in (rs.tint_colors or []) if c]
            if cols and rs.tint_max > 0:
                op = lr.uniform(min(rs.tint_min, rs.tint_max), max(rs.tint_min, rs.tint_max)) / 100.0
                c1 = lr.choice(cols)
                if len(cols) > 1 and lr.random() < rs.tint_gradient_chance:
                    c2 = lr.choice([c for c in cols if c != c1])
                    x0, y0 = lr.choice([(0, 0), (W, 0), (0, H), (W, H)])
                    x1, y1 = W - x0, H - y0
                    gpng = self.gradient_png(W, H, c1, c2, x0, y0, x1, y1)
                    args += ["-loop", "1", "-framerate", str(F), "-i", gpng]
                    filters.append(f"[{idx}:v]format=yuv420p[tint]")
                    filters.append(f"[{cur}][tint]blend=all_mode=normal:all_opacity={op:.3f}:shortest=1,format=yuv420p[vt]")
                    idx += 1
                    self.log(f"look: tint {c1}+{c2} gradient {op*100:.0f}%, hue {hue:+.1f}, sat {sat:.2f}")
                    self.recipe["tint"] = f"{c1} + {c2} {op*100:.0f}%"
                else:
                    r_, g_, b_ = _hex_rgb(c1)
                    # flat tint as a colour source blended in (cheaper than drawbox per frame)
                    args += ["-f", "lavfi", "-i", f"color=c=0x{r_:02X}{g_:02X}{b_:02X}:s={W}x{H}:r=1"]
                    filters.append(f"[{idx}:v]format=yuv420p[tint]")
                    filters.append(f"[{cur}][tint]blend=all_mode=normal:all_opacity={op:.3f}:shortest=1,format=yuv420p[vt]")
                    idx += 1
                    self.log(f"look: tint {c1} {op*100:.0f}%, hue {hue:+.1f}, sat {sat:.2f}")
                    self.recipe["tint"] = f"{c1} {op*100:.0f}%"
                cur = "vt"

        # black layer / darker edges (channel sliders) - on the picture, under the effects (effects stay bright)
        bl = max(0.0, min(1.0, float(getattr(rs, "black_layer", 0.0) or 0.0)))
        if bl >= 0.01:
            k_ = 1.0 - bl
            filters.append(f"[{cur}]lutyuv=y='16+(val-16)*{k_:.3f}':u='128+(val-128)*{k_:.3f}':v='128+(val-128)*{k_:.3f}'[vbl]")
            self._gs("dim", len(filters) - 1, len(filters), k=round(k_, 3))
            cur = "vbl"
        ed = max(0.0, min(1.0, float(getattr(rs, "edge_dark", 0.0) or 0.0)))
        if ed >= 0.01:
            filters.append(f"[{cur}]vignette=angle={0.12 + 0.75 * ed:.3f},format=yuv420p[vvg]")
            self._gs("vignette", len(filters) - 1, len(filters), angle=round(0.12 + 0.75 * ed, 3))
            cur = "vvg"
        if bl >= 0.01 or ed >= 0.01:
            self.log(f"black layer {bl*100:.0f}% · darker edges {ed*100:.0f}%")

        # Hill (23 Nov 2026): B&W only on the footage (like his Filmora: the B&W Style filter sits under the author
        # photo and the effects) -> grey here, before the photo; effects keep their own soft colour
        self._mono_done = False
        if self._bw(project) and getattr(rs, "bw_footage_only", False):
            cur = self._mono_step(filters, cur, footage_only=True)
            self._mono_done = True

        # author photo: over the colour, under every effect (22 Oct 2026) - or, with "author on top" (24 Nov 2026),
        # put on at the very end so every effect sits under the photo and the photo stays clean
        if not getattr(self, "_author_top", False):
            cur, idx = self._author_layers(project, args, filters, cur, idx)
        self._author_defer = False
        cur, idx = self._recipe_rest_apply(project, args, filters, cur, idx)

        # effect layers (random mix per video)
        rng = random.Random(self._video_seed)
        valid_combos = []
        for combo in project.combos:
            fxs = [project.effects[i] for i in combo if 0 <= i < len(project.effects)]
            if fxs and all(f.enabled and os.path.exists(f.path) for f in fxs):
                valid_combos.append(fxs)
        if valid_combos:
            last = self._last_combo
            choices = [c for c in valid_combos if [id(f) for f in c] != last] or valid_combos
            pool = rng.choice(choices)
            self._last_combo = [id(f) for f in pool]
        else:
            pool = [fx for fx in project.effects if fx.enabled and os.path.exists(fx.path)]
            if rs.effect_mix and 0 < rs.effect_mix < len(pool):
                pool = rng.sample(pool, rs.effect_mix)
        chosen: list[EffectLayer] = []
        fx_off = not getattr(rs, "effects_on", True)
        rec_ovl = style == "filmora" and bool(getattr(self, "_recipe_has_ovl", False))
        if fx_off or (style == "filmora" and not self._mix_kind) or rec_ovl:
            pool = []                                # colour only / the Filmora set brings its own overlays: no more on top
            if rec_ovl and not fx_off:
                self.log("effects: the Filmora set's own overlays only (nothing extra on top)")
        elif project.lib_effects and not rec_ovl:    # library ON: the library pair replaces your own effect clips
            lib = self._library_effects(project)
            if style == "filmora" and self._mix_kind:  # mix + Filmora recipe: its own overlays + ONE library effect (never over)
                lib = lib[:1]
            chosen.extend(lib)
            pool = []
        fxs = max(0.1, min(1.0, float(getattr(rs, "fx_strength", 0.4) or 0.4)))
        for fx in pool:
            e = EffectLayer(**asdict(fx))
            e.opacity = max(0.08, min(1.0, float(e.opacity or 0.9) * fxs / 0.9))   # own clip at 90% = the strength
            if rs.effect_vary:
                e.opacity = max(0.08, min(1.0, e.opacity * rng.uniform(0.85, 1.1)))
                e.speed = max(0.4, min(2.0, (e.speed or 1.0) * rng.uniform(0.88, 1.0)))   # never faster - calm
            chosen.append(e)
        if fx_off:
            self.log("effects OFF - colour only")
            self.recipe["effects"] = ["none (colour only)"]
        cap_ = float(getattr(rs, "fx_cap", 0) or 0)
        if cap_ > 0:                                 # 26 Dec 2026: the channel's light-effect cap wins over every boost
            for e in chosen:
                if (e.opacity or 0) > cap_:
                    e.opacity = cap_ * rng.uniform(0.9, 1.0) if rs.effect_vary else cap_
            self.log(f"effects: light cap {cap_*100:.0f}% (just visible)")
        if chosen:
            self.log("effects: " + ", ".join(f"{os.path.basename(e.path)} ({e.mode} {e.opacity:.2f} x{e.speed:.2f})"
                                             for e in chosen))
            def _fxlabel(e):
                nm_ = e.name or Path(e.path).stem
                if not re.match(r"^(Filmora|CapCut|Facebook|Library|Own|Built-in)\b", nm_):
                    nm_ = f"{source_of(e.path, self.app_dir)} clip: {nm_}"      # always say where it comes from
                return f"{nm_} {e.opacity*100:.0f}%"
            fxr = [_fxlabel(e) for e in chosen]
            if getattr(self, "_chapter_seed", None) is not None:
                self.recipe.setdefault("effects_per_chapter", []).append(" + ".join(fxr))
            self.recipe["effects"] = fxr
        for k, fx in enumerate(chosen):
            is_img = Path(fx.path).suffix.lower() in IMAGE_EXT
            loop_path = fx.path
            if not is_img and fx.mode == "luma" and self.fast_graph:
                # speed: the luma effect made once into a clip with alpha -> here only an overlay
                lp_ = fx.path if fx.lib else self.seamless_effect(fx.path)
                op_ = max(0.0, min(1.0, float(fx.opacity)))
                sp_ = max(0.25, min(4.0, float(fx.speed or 1.0)))
                bk_ = self._bake_luma_fx(lp_, W, H, F, sp_, op_)
                if bk_:
                    off = float(getattr(self, "_effect_offset", 0.0) or 0.0)
                    pre = self._loop_in(args, bk_, off)
                    filters.append(f"[{idx}:v]{pre}null[bk{k}]")
                    filters.append(f"[{cur}][bk{k}]overlay=0:0:shortest=1:format=auto,format=yuv420p[vf{k}]")
                    self._gs("fx_alpha", len(filters) - 2, len(filters), input=idx, src="yuva", chain=f"[{idx}:v]{pre}")
                    cur = f"vf{k}"
                    idx += 1
                    continue
            if is_img:
                args += ["-loop", "1", "-framerate", str(F), "-i", fx.path]
            else:
                loop_path = fx.path if (fx.lib or fx.mode in ("stack", "ovrblend")) else self.seamless_effect(fx.path)
                off = float(getattr(self, "_effect_offset", 0.0) or 0.0)
                spd = max(0.25, min(4.0, float(fx.speed or 1.0)))
                pre_ = self._loop_in(args, loop_path, off, spd)
            op = max(0.0, min(1.0, float(fx.opacity)))
            spd = max(0.25, min(4.0, float(fx.speed or 1.0)))
            pts = f"setpts={1/spd:.4f}*PTS," if abs(spd - 1.0) > 1e-3 else ""
            if not is_img:
                pts = pre_ + pts               # part 2..: the clip starts inside its loop (trim), then its speed
            mode = fx.mode
            if mode == "stack" and not is_img:
                # Filmora set overlay: colour on the top half, alpha (grey) on the bottom half - like in the recipes
                filters.append(f"[{idx}:v]{pts}fps={F},split[fs{k}c][fs{k}m]")
                filters.append(f"[fs{k}c]crop=iw:ih/2:0:0,scale={W}:{H},format=gbrp[fs{k}cc]")
                filters.append(f"[fs{k}m]crop=iw:ih/2:0:ih/2,scale={W}:{H},format=gray[fs{k}mm]")
                filters.append(f"[fs{k}cc][fs{k}mm]alphamerge,format=rgba{_aa(op)}[fx{k}]")
                filters.append(f"[{cur}][fx{k}]overlay=0:0:shortest=1:format=auto,format=yuv420p[vf{k}]")
                self._gs("fx_alpha", len(filters) - 5, len(filters), input=idx, src="stack",
                         chain=f"[{idx}:v]{pts}fps={F}", amul=op)
                cur = f"vf{k}"
                idx += 1
                continue
            if mode == "ovrblend" and not is_img:
                # Filmora overlay-blend clip (grey 50 % = no change), e.g. Old Movie 2 dust / vignette
                filters.append(f"[{idx}:v]{pts}fps={F},scale={W}:{H},format=gbrp[fx{k}]")
                filters.append(f"[{cur}]format=gbrp[bg{k}]")
                filters.append(f"[bg{k}][fx{k}]blend=all_mode=overlay:all_opacity={op:.3f}:shortest=1,format=yuv420p[vf{k}]")
                self._gs("fx_blend", len(filters) - 3, len(filters), input=idx, src="yuv",
                         chain=f"[{idx}:v]{pts}fps={F},scale={W}:{H}", mode="overlay", opacity=op, gain=1.0)
                cur = f"vf{k}"
                idx += 1
                continue
            if mode == "overlay":
                if not is_img and not has_alpha(self.ffprobe, fx.path):
                    self.log(f"effect {os.path.basename(fx.path)} has no alpha channel -> using screen blend")
                    mode = "screen"
            if mode == "luma":
                # solid things (petals, leaves, snow, butterflies): alpha from brightness, true colour back
                # -> they keep their own colour even over bright footage (screen would wash them out)
                filters.append(f"[{idx}:v]{pts}fps={F},scale={W}:{H},format=gbrp,split[fc{k}][fa{k}]")
                filters.append(f"[fa{k}]format=gray,lut=y='min(255,val*2.4)'[fl{k}]")
                filters.append(f"[fc{k}]format=gbrap[fcr{k}]")
                filters.append(f"[fcr{k}][fl{k}]alphamerge,unpremultiply=inplace=1,format=rgba,"
                               f"colorchannelmixer=aa={op:.3f}[fx{k}]")
                filters.append(f"[{cur}][fx{k}]overlay=0:0:shortest=1:format=auto,format=yuv420p[vf{k}]")
                cur = f"vf{k}"
                idx += 1
                continue
            if mode == "overlay":
                filters.append(f"[{idx}:v]{pts}fps={F},scale={W}:{H},format=rgba,"
                               f"colorchannelmixer=aa={op:.3f}[fx{k}]")
                filters.append(f"[{cur}][fx{k}]overlay=0:0:shortest=1:format=auto,format=yuv420p[vf{k}]")
                self._gs("fx_alpha", len(filters) - 2, len(filters), input=idx, chain=filters[-2], src="rgba")
            else:
                bm = {"screen": "screen", "lighten": "lighten", "add": "addition"}.get(mode, "screen")
                # blend in RGB: in YUV the screen blend also brightens the colour planes -> the whole
                # picture turns pink / washed out.  In RGB a black effect background changes nothing.
                gain = self._fx_gain(loop_path) if not is_img else 1.0
                lv = f"colorlevels=rimax={1/gain:.3f}:gimax={1/gain:.3f}:bimax={1/gain:.3f}," if gain > 1.05 else ""
                if gain > 1.05:
                    self.log(f"effect {os.path.basename(fx.path)}: x{gain:.1f} brighter (dim clip)")
                filters.append(f"[{idx}:v]{pts}fps={F},scale={W}:{H},format=gbrp,{lv}null[fx{k}]")
                fxi0 = len(filters) - 1
                tail = f",format=yuv420p[{cur}]"
                pi = next((j for j in range(len(filters) - 2, -1, -1) if filters[j].endswith(tail)), None)
                if pi is not None and sum(f_.count(f"[{cur}]") for f_ in filters) == 1:
                    filters[pi] = filters[pi][:-len(tail)] + f",format=gbrp[{cur}]"     # speed: stay in RGB
                filters.append(f"[{cur}]format=gbrp[bg{k}]")
                if self.fast_graph:
                    # speed: the same blend as a 256x256 table per colour plane (lut2) - exact same maths, about
                    # 2x faster than the blend filter's per-pixel code
                    ex_ = {"screen": "x+{o}*((255-(255-x)*(255-y)/255)-x)", "lighten": "x+{o}*(max(x,y)-x)",
                           "addition": "x+{o}*(min(255,x+y)-x)"}[bm].format(o=f"{op:.3f}")
                    filters.append(f"[bg{k}][fx{k}]lut2=c0='{ex_}':c1='{ex_}':c2='{ex_}':shortest=1,"
                                   f"format=yuv420p[vf{k}]")
                else:
                    filters.append(f"[bg{k}][fx{k}]blend=all_mode={bm}:all_opacity={op:.3f}:shortest=1,"
                                   f"format=yuv420p[vf{k}]")
                if self._gspec is not None:
                    self._gs("fx_blend", fxi0, fxi0 + 1, chain=f"[{idx}:v]{pts}fps={F},scale={W}:{H}", mode=bm,
                             opacity=op, gain=gain if gain > 1.05 else 1.0, src="yuv", input=idx)
                    self._gs("fx_blend_part", len(filters) - 2, len(filters))
            cur = f"vf{k}"
            idx += 1

        # old movie: grain + projector flicker + tiny gate weave (on the whole picture, like real film)
        of = max(0.0, min(1.0, float(getattr(rs, "old_film", 0.0) or 0.0)))
        if of > 0:
            g = int(4 + 14 * of)
            wv = max(2, int(round(W * 0.002 * of * 2))) * 2
            filters.append(f"[{cur}]crop=w={W - wv}:h={H - wv}:x='{wv // 2}+{wv / 2.2:.2f}*sin(2*PI*t*1.7)':"
                           f"y='{wv // 2}+{wv / 2.2:.2f}*sin(2*PI*t*2.3+1)',scale={W}:{H},"
                           f"eq=brightness='{0.018 * of:.4f}*sin(2*PI*t*7.3)+{0.012 * of:.4f}*sin(2*PI*t*13.7)':eval=frame,"
                           f"vignette=angle={0.35 + 0.25 * of:.3f},noise=alls={g}:allf=t+u,format=yuv420p[vold]")
            cur = "vold"
            self.recipe["old_film"] = f"{int(of * 100)}%"

        # black & white (Napoleon Hill): the whole picture grey - colour, author photo and effects - with a soft
        # tone of its own per video (neutral / warm / sepia / cool / selenium); frame and logos stay as they are
        if self._bw(project) and not getattr(self, "_mono_done", False):
            cur = self._mono_step(filters, cur)

        # author on top (24 Nov 2026): the photo over the footage AND every effect / overlay / grain, like the
        # competitor Arjun showed (sparks and film effects stay behind the person); frame + logos still go above
        if getattr(self, "_author_top", False):
            cur, idx = self._author_layers(project, args, filters, cur, idx)
            self._author_top = False

        # frame (framelib: many styles, one transparent PNG + where the video sits)
        fr = project.frame
        if fr.enabled:
            try:
                import framelib
                fid = fr.style if framelib.exists(fr.style) else "rounded"
                if fr.random:
                    pool = [x for x in (fr.styles or []) if framelib.exists(x)] or framelib.all_ids()
                    fid = random.Random((self._video_seed or 0) ^ 0xF4A3E).choice(pool)
                # a ready-made frame brings its own colours + thickness; a plain style uses the channel's settings
                style, f_col, f_acc, f_px = framelib.resolve(fid, fr.color, fr.accent, int(fr.border_px))
                png, (fx_, fy_, fw_, fh_), fr_r = framelib.build(style, W, H, str(self.app_dir / "cache" / "frames"),
                                                                   f_col, f_acc, f_px,
                                                                   int(fr.radius_px) if fid == style else -1)
                fr = FrameSettings(**{**asdict(fr), "color": f_col})
                self.recipe["frame"] = framelib.name_of(fid)
                shrink = style in framelib.SHRINK and (fr.shrink or style == "blur_bg")
                if shrink:
                    if style == "blur_bg":
                        mpng = framelib.mask(W, H, fw_, fh_, fr_r, str(self.app_dir / "cache" / "frames"))
                        args += ["-loop", "1", "-framerate", str(F), "-i", mpng]
                        midx = idx
                        idx += 1
                        filters.append(f"[{cur}]split[fbA][fbB]")
                        filters.append(f"[fbA]scale={max(16, W // 8)}:{max(16, H // 8)},boxblur=6:2,scale={W}:{H},"
                                       f"eq=brightness=-0.06:saturation=0.9,format=yuv420p[fbg]")
                        filters.append(f"[fbB]scale={fw_}:{fh_},format=yuva420p[fsm]")
                        filters.append(f"[{midx}:v]format=gray,scale={fw_}:{fh_}[fmk]")
                        filters.append("[fsm][fmk]alphamerge[fsa]")
                        filters.append(f"[fbg][fsa]overlay={fx_}:{fy_}:shortest=1,format=yuv420p[vp]")
                    else:
                        filters.append(f"[{cur}]scale={fw_}:{fh_},pad={W}:{H}:{fx_}:{fy_}:color={_ff_color(fr.color)}[vp]")
                    cur = "vp"
                if self.fast_graph:
                    args += ["-i", png]                # one picture, read once (not 30 times a second)
                    filters.append(f"[{idx}:v]format=yuva420p[frm]")
                    filters.append(f"[{cur}][frm]overlay=0:0:eof_action=repeat:format=auto,format=yuv420p[vfr]")
                    if not shrink:
                        self._gs("frame", len(filters) - 2, len(filters), chain=f"[{idx}:v]", x=0, y=0, w=W, h=H)
                else:
                    args += ["-loop", "1", "-framerate", str(F), "-i", png]
                    filters.append(f"[{idx}:v]format=rgba[frm]")
                    filters.append(f"[{cur}][frm]overlay=0:0:shortest=1:format=auto,format=yuv420p[vfr]")
                idx += 1
                cur = "vfr"
            except Exception as e:
                self.log(f"frame skipped: {e}")

        # overlays: text / image logos
        k = 0
        vary = random.Random((self._video_seed or 0) ^ 0x10C0)
        for ov in project.overlays:
            if not ov.enabled:
                continue
            if getattr(rs, "logo_vary", True) and getattr(ov, "motion", "none") != "drift":
                # a tiny, natural difference per video (place, size, strength) - same logo, never pixel-identical
                ov = Overlay(**{**asdict(ov)})
                ov.margin_x = max(0, int(ov.margin_x * vary.uniform(0.85, 1.2)))
                ov.margin_y = max(0, int(ov.margin_y * vary.uniform(0.85, 1.2)))
                ov.opacity = max(0.05, min(1.0, ov.opacity + vary.uniform(-0.05, 0.03)))
                if ov.kind == "image":
                    ov.width_pct = ov.width_pct * vary.uniform(0.96, 1.04)
                else:
                    ov.font_size = max(8, int(ov.font_size * vary.uniform(0.96, 1.04)))
            if ov.kind == "image":
                if not ov.path or not os.path.exists(ov.path):
                    continue
                drift_ = ((ov.motion or "none") == "drift" and not self._preview_still) or not self.fast_graph
                # a still logo: ONE picture, read and converted once, shown on every frame (eof_action=repeat)
                args += (["-loop", "1", "-framerate", str(F), "-i", ov.path] if drift_ else ["-i", ov.path])
                lw = max(16, int(W * max(1.0, min(80.0, float(ov.width_pct))) / 100.0))
                x, y = self._pos_expr(ov.position, int(ov.margin_x), int(ov.margin_y), "w", "h", "W", "H", ov.x_pct, ov.y_pct)
                if (ov.motion or "none") == "drift":
                    x, y = "(W-w)/2", "(H-h)/2"
                op = max(0.0, min(1.0, float(ov.opacity)))
                still = None if ((ov.motion or "none") == "drift" and not self._preview_still) else \
                    self._logo_still(ov.path, lw, self._logo_h(ov.path, lw), op)
                cv_ = "rgba" if drift_ else "rgba,format=yuva420p"
                ea_ = "shortest=1" if drift_ else "eof_action=repeat"
                if still:
                    args[-1] = still
                    filters.append(f"[{idx}:v]format={cv_}[lg{k}]")
                else:
                    filters.append(f"[{idx}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa={op:.3f}"
                                   f"{'' if drift_ else ',format=yuva420p'}[lg{k}]")
                if (ov.motion or "none") == "drift" and not self._preview_still:
                    filters.pop()
                    self._smooth_drift_logo(project, ov, k, idx, cur, lw, op, W, H, F, filters, args)
                elif (ov.motion or "none") == "hop":
                    self._hop_info = None
                    hx, hy = self._hop_expr(project, ov, k, "w", "h", "W", "H", "t")
                    filters.append(f"[{cur}][lg{k}]overlay=x='{hx}':y='{hy}':eval=frame:{ea_}:format=auto,"
                                   f"format=yuv420p[vo{k}]")
                    if self._gspec is not None and not drift_:
                        try:
                            import gpugraph
                            if still:
                                lw_, lh_ = gpugraph.png_size(still)
                            else:
                                iw_, ih_ = gpugraph.png_size(ov.path)
                                lw_, lh_ = lw, max(1, int(round(lw * ih_ / iw_)))
                            hi_ = self._hop_info
                            if hi_:
                                hop = {"I": hi_[0], "step": hi_[1], "off": hi_[2],
                                       "pos": [(gpugraph.eval_pos(a_, W, H, lw_, lh_), gpugraph.eval_pos(b_, W, H, lw_, lh_))
                                               for a_, b_ in hi_[3]]}
                                self._gs("logo", len(filters) - 2, len(filters), chain=filters[-2], x=0, y=0,
                                         w=lw_, h=lh_, hop=hop)
                            else:
                                self._gs("logo", len(filters) - 2, len(filters), chain=filters[-2],
                                         x=gpugraph.eval_pos(hx, W, H, lw_, lh_), y=gpugraph.eval_pos(hy, W, H, lw_, lh_),
                                         w=lw_, h=lh_)
                        except Exception as e_:
                            self.log(f"GPU: logo place not known ({e_})")
                else:
                    filters.append(f"[{cur}][lg{k}]overlay={x}:{y}:{ea_}:format=auto,format=yuv420p[vo{k}]")
                    if self._gspec is not None and not drift_:
                        try:
                            import gpugraph
                            if still:
                                lw_, lh_ = gpugraph.png_size(still)
                            else:
                                iw_, ih_ = gpugraph.png_size(ov.path)
                                lw_, lh_ = lw, max(1, int(round(lw * ih_ / iw_)))
                            self._gs("logo", len(filters) - 2, len(filters), chain=filters[-2],
                                     x=gpugraph.eval_pos(x, W, H, lw_, lh_), y=gpugraph.eval_pos(y, W, H, lw_, lh_),
                                     w=lw_, h=lh_)
                        except Exception as e_:
                            self.log(f"GPU: logo position not known ({e_})")
                idx += 1
            else:
                if not (ov.text or "").strip():
                    continue
                x, y = self._pos_expr(ov.position, int(ov.margin_x), int(ov.margin_y), "tw", "th", "w", "h", ov.x_pct, ov.y_pct)
                if (ov.motion or "none") == "drift":
                    x, y = "(w-tw)/2", "(h-th)/2"
                # text goes through a file: multi-line logos and any special characters are safe
                tdir = self.app_dir / "cache"
                tdir.mkdir(exist_ok=True)
                tfile = tdir / f"text_{abs(hash(ov.text)) & 0xFFFFFFFF:08x}.txt"
                tfile.write_text(ov.text.replace("\\n", "\n"), encoding="utf-8")
                parts = [f"textfile='{_ff_escape_path(str(tfile))}'",
                         f"line_spacing={max(0, int(ov.font_size * 0.1))}",
                         f"fontsize={int(ov.font_size)}",
                         f"fontcolor={_ff_color(ov.color, float(ov.opacity))}"]
                if (ov.motion or "none") == "drift" and not self._preview_still:
                    dx, dy, en = self._drift_expr(project, ov, k, "tw", "th", "w", "h", "t")
                    parts += [f"x='{dx}'", f"y='{dy}'", f"enable='{en}'"]
                elif (ov.motion or "none") == "hop":
                    hx, hy = self._hop_expr(project, ov, k, "tw", "th", "w", "h", "t")
                    parts += [f"x='{hx}'", f"y='{hy}'"]
                else:
                    parts += [f"x={x}", f"y={y}"]
                if ov.font_path and os.path.exists(ov.font_path):
                    parts.append(f"fontfile='{_ff_escape_path(ov.font_path)}'")
                else:
                    parts.append("font='Sans'")
                if ov.shadow:
                    sh = max(1, int(ov.font_size) // 18)
                    parts.append(f"shadowcolor={_ff_color(ov.shadow_color, float(ov.opacity) * 0.8)}")
                    parts.append(f"shadowx={sh}:shadowy={sh}")
                filters.append(f"[{cur}]drawtext={':'.join(parts)}[vo{k}]")
            cur = f"vo{k}"
            k += 1

        if self.fast_graph:
            # speed: the colour LUT on 16-bit planar RGB with tetrahedral interpolation uses ffmpeg's SIMD code
            # (about 5x faster than 8-bit trilinear, same colour - tetrahedral is even a little more exact)
            pat = re.compile(r"lut3d=file=('(?:[^'\\]|\\.)*'|[^:,\[\]]+):interp=(?:trilinear|nearest)")
            for i_, f_ in enumerate(filters):
                if "lut3d=" in f_:
                    filters[i_] = pat.sub(lambda m_: f"format=gbrp16le,lut3d=file={m_.group(1)}:interp=tetrahedral", f_)
        return cur, idx

    @staticmethod
    def _footage_only(project: Project) -> list[str]:
        """Footage list without any file that is used as an effect (an effect clip inside the footage folder was
        being played as footage)."""
        footage = project.footage_files or list_footage(project.footage_folder)
        fx = {os.path.normcase(os.path.abspath(e.path)) for e in project.effects if e.path}
        return [f for f in footage if os.path.normcase(os.path.abspath(f)) not in fx]

    # ---- libraries (looklib.py: 1,200 colour looks, fxlib.py: 3,000 effect designs)
    # Rule: an effect or a colour look used once on a channel is NEVER used again on that channel.
    #   data\library_used.json  ->  {"<channel>": {"looks": [...], "effects": [...]}}
    #   Written only after a video is finished (a failed / stopped video does not use anything up).
    def _used_file(self) -> Path:
        return self.app_dir / "data" / "library_used.json"

    def _lib_used(self) -> dict:
        try:
            return json.loads(self._used_file().read_text(encoding="utf-8"))
        except Exception:
            return {}

    # ---- same footage on many channels: each channel gets a different colour group + different effect styles
    def _marks_file(self) -> Path:
        return self.app_dir / "data" / "footage_marks.json"

    def _footage_marks(self) -> dict:
        try:
            return json.loads(self._marks_file().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _others_on_footage(self) -> tuple[set, set]:
        """Colour groups and effect styles OTHER channels already used on the footage of this video."""
        from collections import Counter
        tones, styles = Counter(), Counter()
        marks = self._footage_marks()
        for f in self.recipe.get("footage", []) or []:
            for m in marks.get(f, []):
                if m.get("ch") != (self.channel or "default"):
                    if m.get("tone"):
                        tones[m["tone"]] += 1
                    styles.update(m.get("styles", []))
        return tones, styles

    def _marks_commit(self) -> None:
        try:
            ss = self._seed_set()
            lid = next((v for k, v in self._lib_pick.items() if k[0] == "look" and k[1] in ss), None)
            rid = next((v for k, v in self._lib_pick.items() if k[0] == "recipe" and k[1] in ss), None)
            fx = self._lib_pick.get(("fx", self._video_seed)) or []
            if not (lid or fx or rid) or not self.recipe.get("footage"):
                return
            marks = self._footage_marks()
            m = {"ch": self.channel or "default", "tone": ("R:" + rid) if rid else (lid.split("|")[0] if lid else ""),
                 "styles": [e.split("|")[0] for e in fx], "t": int(time.time())}
            for f in self.recipe["footage"]:
                lst = marks.setdefault(f, [])
                lst.append(m)
                del lst[:-200]
            p = self._marks_file()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(marks), encoding="utf-8")
            os.replace(tmp, p)
        except Exception as e:
            self.log(f"footage marks not saved: {e}")

    # ---- across ALL channels: a colour look + effect PAIR is never used twice (channel 1 colour A + effect A ->
    #      channel 2 may take colour A, but with effect B / D ..., never A again). 1,200 looks x 3,000 effects.
    def _pairs_used(self) -> set:
        return set(self._lib_used().get("_pairs", []))

    def _picked(self, kinds: tuple) -> list:
        ss = self._seed_set()
        out = []
        for k, v in self._lib_pick.items():
            if k[0] in kinds and k[1] in ss and v:
                out += v if isinstance(v, list) else [v]
        return out

    def _pair_filter(self, cands: list, kind: str, need: int = 1) -> list:
        """Drop candidates whose pair with what this video already picked was used on ANY channel."""
        try:
            other = self._picked(("fx",) if kind == "look" else ("look", "look2", "recipe"))
            if not other:
                return cands
            pu = self._pairs_used()
            if not pu:
                return cands
            if kind == "look":
                keep = [x for x in cands if not any(f"{x}::{f}" in pu for f in other)]
            else:
                keep = [x for x in cands if not any(f"{l}::{x}" in pu for l in other)]
            if len(keep) >= max(1, need):
                if len(keep) < len(cands):
                    self.log(f"{len(cands) - len(keep)} {kind}(s) skipped: that colour + effect pair was used on another channel")
                return keep
        except Exception:
            pass
        return cands

    def _lib_history(self) -> dict:
        """What this channel has used already."""
        ch = self._lib_used().get(self.channel or "default", {})
        def _r(k):                             # just after a new round: the old round's last ones stay out a while
            cur_ = ch.get(k, [])
            last_ = ch.get("_last_round_" + k, [])
            return cur_ + last_ if len(cur_) < len(last_) else cur_
        return {"looks": _r("looks"), "effects": _r("effects"), "authors": ch.get("authors", []),
                "recipes": ch.get("recipes", []), "recipe_last": ch.get("recipe_last", "")}

    LH_ONLY = ("lh hindi 1", "lh hindi 2", "Hill 3 - Mindshift Psychology", "Hill English 1 - Hills Evening Study")   # 20 Dec 2026: colour-turn + effect-count fixes, only these channels (Hill 3 added 21 Dec)

    def _lib_commit(self) -> None:
        ss = self._seed_set()
        picks = [("look" if k[0] == "look2" else k[0], v) for k, v in self._lib_pick.items() if k[1] in ss and k[0] in ("look", "look2", "fx", "recipe", "mix", "author")]
        if not picks:
            return
        allu = self._lib_used()
        ch = allu.setdefault(self.channel or "default", {"looks": [], "effects": []})
        try:                                   # global pair list: look x effect used together (any channel)
            lk = [v for k_, v in picks if k_ in ("look", "recipe") and isinstance(v, str)]
            fx = [x for k_, v in picks if k_ == "fx" for x in (v if isinstance(v, list) else [v])]
            if lk and fx:
                pairs = set(allu.get("_pairs", []))
                pairs.update(f"{l}::{f}" for l in lk for f in fx)
                allu["_pairs"] = sorted(pairs)[-400000:]
        except Exception:
            pass
        for kind, v in picks:
            items = v if isinstance(v, list) else [v]
            if kind == "mix":
                ch.setdefault("mix", []).extend(items)
                del ch["mix"][:-50]
                continue
            key = {"look": "looks", "recipe": "recipes", "author": "authors"}.get(kind, "effects")
            nr = getattr(self, "_new_round", set())
            if key in nr:                      # new round: the old round's list is cleared once, the last 300 kept apart
                kp_ = int(getattr(self, "_round_keep", {}).get(key, 300))
                ch["_last_round_" + key] = ch.get(key, [])[-kp_:] if kp_ > 0 else []
                ch[key] = []
                nr.discard(key)
            for it in items:
                if key == "looks" and (self.channel or "") in self.LH_ONLY and it in ch.setdefault(key, []):
                    ch[key].remove(it)         # 20 Dec 2026: a used colour moves to the end -> the starred colours really
                                               # take turns (it stayed first and the same colour came on every video)
                if it not in ch.setdefault(key, []):
                    ch[key].append(it)
            if kind == "recipe":
                ch["recipe_last"] = items[-1]
                tot = len((self._recipes() or {}).get("recipes", []))
                if tot and len(set(ch["recipes"])) >= tot:      # all used -> next video starts a new round
                    ch["recipes"] = []
                    self.log(f"all {tot} Filmora recipes used on '{self.channel}' -> new round starts")
        try:
            self._used_file().parent.mkdir(exist_ok=True)
            tmp = self._used_file().with_suffix(".tmp")
            tmp.write_text(json.dumps(allu, indent=1), encoding="utf-8")
            os.replace(tmp, self._used_file())
        except Exception as e:
            self.log(f"could not save the used-effects list: {e}")

    def _lib_remember(self, kind: str, item: str, keep: int) -> None:
        pass                                   # kept for old callers - saving happens in _lib_commit

    # ---- "mix": every video another colour source (library light + dark, LUT looks, Filmora recipes)
    def _lut_pool(self, project: Project) -> list[str]:
        ban = set(project.lib_look_ban or [])
        src = (getattr(project.render, "colour_source", "all") or "all").lower()
        out = [p_ for p_, _n in shared_filter_luts(self.app_dir) if ("lut:" + p_) not in ban]
        if src == "bw":                             # black & white: only the B&W looks (filters\bw)
            return [p_ for p_ in out if Path(p_).parent.name.lower() == "bw"]
        out = [p_ for p_ in out if Path(p_).parent.name.lower() != "bw"]      # B&W looks never in colour videos
        if src in ("facebook", "filmora", "capcut"):
            out = [p_ for p_ in out if Path(p_).parent.name.lower() == src]
        tone = self._tone(project)
        if tone == "bright":
            out = [p_ for p_ in out if self._cube_dl(p_) >= -1.5]        # a filter that makes the picture darker: not now
        elif tone == "moody":
            out = [p_ for p_ in out if self._cube_dl(p_) < -1.5]
        if src in ("all", "facebook"):              # the look bank: thousands of looks from Facebook reels (tiny JSON)
            try:
                import lookbank
                br = getattr(self, "_mix_br", None)
                dark_ok = br is None or br >= 0.30            # dark footage never gets a dark (moody) look on top
                for lk in lookbank.load(self.app_dir):
                    if ("lut:bank:" + lk["id"]) in ban:
                        continue
                    if tone == "bright" and (lk.get("dark") or lk.get("dl", 0) < -1.5 or lk["p"][15] < 1.0):
                        continue                  # bright = light AND colourful (faded grey-green looks are left out)
                    if tone == "moody" and not (lk.get("dark") or lk.get("dl", 0) < -2):
                        continue
                    if tone == "mix" and not dark_ok and lk.get("dark"):
                        continue
                    out.append("bank:" + lk["id"])
            except Exception as e:
                self.log(f"look bank not read: {e}")
        return out

    @staticmethod
    def _bw(project) -> bool:
        """'Black & white (Napoleon Hill)': every video black & white - B&W looks / sets, film effects, all grey"""
        rs = project.render                       # colour OFF (effects only / logo only ...): no B&W either
        return (getattr(rs, "colour_source", "all") or "all").lower() == "bw" and bool(getattr(rs, "look_random", True))

    BW_RE = re.compile(r"B&W|Noir|BnW|Black.?and.?White|Silent Film|Monochrome", re.I)
    # Napoleon Hill / author look (old film): grain, dirt, scratches, projector, glitch ... - ONLY on black & white
    # channels.  On a colour channel (Hay's Healing ...) they looked wrong (Arjun, 4 Nov 2026: "biggest problem").
    OLDFILM_RE = re.compile(r"grain|dirt|scratch|8\s?mm|16\s?mm|super\s?8|film\s?(burn|roll|damage|dust|noise|texture|overlay|effect)|"
                            r"roll.?film|projector|flicker|noise|vhs|glitch|damage|grunge|silent.?film|old.?film|"
                            r"sepia|b&w|noir|monochrome|black.?and.?white", re.I)
    OLDFILM_STYLES = {"Film Scratches", "Film Dust", "Film Burn", "Projector Flicker"}

    def _oldfilm(self, x: str) -> bool:
        """an effect id (library or own:<clip>) of the old-film / Napoleon Hill kind"""
        if x.startswith("own:"):
            return bool(self.OLDFILM_RE.search(Path(x[4:]).stem.replace("_", " ")))
        return x.split("|")[0] in self.OLDFILM_STYLES

    def _oldfilm_recipe(self, r: dict) -> bool:
        if self._bw_recipe(r):
            return True
        names = [str(l) for l in r.get("layers", [])] + [str(op.get("file") or "") for op in r.get("ops", [])
                                                         if op.get("op") in ("ovl", "add", "ovr")]
        return any(self.OLDFILM_RE.search(Path(n).stem.replace("_", " ")) for n in names if n)

    def _bw_recipe(self, r: dict) -> bool:
        return str(r.get("src", "")).startswith("HILL") or any(self.BW_RE.search(str(l)) for l in r.get("layers", []))

    @staticmethod
    def _tone(project) -> str:
        if (getattr(project.render, "colour_source", "all") or "all").lower() == "bw":
            return "mix"
        t = str(getattr(project.render, "look_tone", "bright") or "bright").lower()
        return t if t in ("bright", "mix", "moody") else "bright"

    _CUBE_DL: dict = {}

    def _cube_dl(self, path: str) -> float:
        """How much a .cube filter lightens (+) or darkens (-) a picture: mean L* change along the grey line.
        Measured once per file (cached in data\\lut_tone.json)."""
        if path.startswith("bank:"):
            return 0.0
        try:
            key = f"{os.path.abspath(path)}|{os.path.getmtime(path):.0f}"
        except OSError:
            return 0.0
        C = Engine._CUBE_DL
        if not C:
            try:
                C.update(json.loads((self.app_dir / "data" / "lut_tone.json").read_text(encoding="utf-8")))
            except Exception:
                C["_"] = 0
        if key in C:
            return float(C[key])
        dl = 0.0
        try:
            import numpy as np
            size, rows = 0, []
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    t = line.strip()
                    if t.upper().startswith("LUT_3D_SIZE"):
                        size = int(t.split()[1])
                    elif t and (t[0].isdigit() or t[0] in "-."):
                        rows.append(t)
            if size and len(rows) >= size ** 3:
                n = size
                idx = [(i * n * n + i * n + i) for i in range(n)]            # r = g = b: the grey line
                out = np.array([[float(v) for v in rows[i].split()[:3]] for i in idx])
                y_out = 0.2126 * out[:, 0] + 0.7152 * out[:, 1] + 0.0722 * out[:, 2]
                y_in = np.linspace(0, 1, n)
                f = lambda y: np.where(y > 0.008856, np.cbrt(np.clip(y, 0, None)), 7.787 * y + 16 / 116)
                lin = lambda c: np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
                L_out = 116 * f(lin(np.clip(y_out, 0, 1))) - 16
                L_in = 116 * f(lin(y_in)) - 16
                sel = (L_in > 8) & (L_in < 92)
                dl = float((L_out[sel] - L_in[sel]).mean())
        except Exception:
            dl = 0.0
        C[key] = round(dl, 2)
        try:
            d = self.app_dir / "data"
            d.mkdir(exist_ok=True)
            (d / "lut_tone.json").write_text(json.dumps(C), encoding="utf-8")
        except Exception:
            pass
        return dl

    def _mix_pick(self, project: Project) -> str:
        """Which source this video's colour comes from - the one this channel used least lately (never the same twice in a row)."""
        key = ("mix", self._ls())
        k = self._lib_pick.get(key)
        if k:
            return k
        src = (getattr(project.render, "colour_source", "all") or "all").lower()
        have = {"lib": src in ("all", "library"), "lut": src != "library" and bool(self._lut_pool(project)),
                "rec": src in ("all", "filmora", "bw") and   # colour only: the recipe's colour without its overlays
                bool([x for x in self.recipe_pool(project) if self._recipe_ok({r["id"]: r for r in self._recipes().get("recipes", [])}[x])])}
        if src == "bw" and getattr(project.render, "hill_sets_only", False):
            if have["rec"]:                      # Hill: only his own Napoleon Hill Filmora sets (look + their effects)
                have = {"lib": False, "lut": False, "rec": True}
            else:
                self.log("Hill sets only: no Napoleon Hill Filmora set found - falling back to the B&W looks")
        if not any(have.values()):
            self.log(f"colour source '{src}': nothing there yet -> colour library")
            have["lib"] = True
        br = self._footage_brightness()
        self._mix_br = br
        weight = {"lib": 0.40, "lut": 0.35, "rec": 0.25}
        if br is not None and br < 0.30:          # dark footage: the real looks keep it lighter; dark recipes less often
            weight = {"lib": 0.35, "lut": 0.45, "rec": 0.20}
        if self._tone(project) == "bright":      # bright: mostly the Facebook reels looks; Filmora sets (often moody) rarely
            weight = {"lib": 0.30, "lut": 0.60, "rec": 0.10}
        hist = self._lib_used().get(self.channel or "default", {}).get("mix", [])[-12:]
        prev_run = [v for k_, v in self._lib_pick.items() if k_[0] == "mix" and k_ != key]
        if prev_run:
            hist = hist + prev_run[-1:]          # the video just before in this run counts too (even if it failed)
        cands = [x for x in ("lib", "lut", "rec") if have[x]]
        if src == "filmora" and "lut" in cands:
            weight = dict(weight, lut=0.55, rec=0.45)
        if src == "bw":                          # B&W looks (81) + the Napoleon Hill Filmora sets (24)
            weight = dict(weight, lut=0.60, rec=0.40)
        if hist and len(cands) > 1:
            cands = [x for x in cands if x != hist[-1]] or cands
        lr = random.Random(self._ls() ^ 0x313C)
        score = {x: weight[x] * lr.uniform(0.6, 1.4) / (1 + hist.count(x)) for x in cands}
        k = max(score, key=score.get)
        self._lib_pick[key] = k
        self.log("colour source: " + ({"lib": "colour library (then black & white)", "lut": "B&W look",
                                       "rec": "Napoleon Hill / B&W Filmora set"} if src == "bw" else
                                      {"lib": "colour library (light + dark)", "lut": "Facebook / Filmora / CapCut look",
                                       "rec": "My Filmora looks (recipe)"})[k])
        return k

    def _auto_dim(self) -> float:
        """Black layer that fits the footage: bright footage 8-16 %, normal 3-9 %, dark footage none."""
        br = self._footage_brightness()
        lr = random.Random(self._ls() ^ 0xD1A)
        if br is None:
            return round(lr.uniform(3, 8))
        if br >= 0.45:
            return round(lr.uniform(8, 16))
        if br >= 0.30:
            return round(lr.uniform(3, 9))
        return 0.0

    _LOOK_TEST: dict = {}
    _LOOK_TINT: dict = {}

    def look_tint(self, cube: str) -> str:
        """warm / cool / green / pink / natural - how this look turns this video's footage ('' = unknown)"""
        sg = getattr(self, "_seg0", None)
        if not sg or not sg[0]:
            return ""
        ck = (cube, sg[0], round(float(sg[1] or 0), 1))
        if ck not in Engine._LOOK_TINT:
            Engine._LOOK_TEST.pop(ck, None)
            self._look_dulls(cube)
        return Engine._LOOK_TINT.get(ck, "")

    def _tint_hist(self) -> dict:
        try:
            return json.loads((self.app_dir / "data" / "look_tints.json").read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _tint_remember(self, key, tint: str) -> None:
        """the colour family of each video, per channel -> the next videos get other families"""
        done = self.__dict__.setdefault("_tint_done", set())
        if not tint or key in done:
            return
        done.add(key)
        try:
            h = self._tint_hist()
            lst = h.setdefault(self.channel or "default", [])
            me = f"|{self._ls()}"
            if any(str(x).endswith(me) for x in lst):
                return                            # this video (resumed / remade) is already in the list
            lst.append(tint + me)
            h[self.channel or "default"] = lst[-20:]
            f = self.app_dir / "data" / "look_tints.json"
            f.parent.mkdir(exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(h, indent=1), encoding="utf-8")
            os.replace(tmp, f)
        except Exception as e:
            self.log(f"colour family not saved: {e}")

    def _look_dulls(self, cube: str) -> str:
        """A look tried on 3 frames of this video's footage: '' = fine, else why it is not bright + colourful."""
        sg = getattr(self, "_seg0", None)
        if not sg or not sg[0] or Path(sg[0]).suffix.lower() not in VIDEO_EXT:
            return ""
        ck = (cube, sg[0], round(float(sg[1] or 0), 1))
        if ck in Engine._LOOK_TEST:
            return Engine._LOOK_TEST[ck]
        kw = _popen_kwargs()
        kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)

        def stats(extra):
            L_, C_, n_ = 0.0, 0.0, 0
            sr = sg_ = sb = 0.0
            for dt in (3, 25, 50):
                try:
                    r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{float(sg[1] or 0) + dt:.2f}", "-i", sg[0],
                                        "-frames:v", "1", "-vf", extra + "scale=96:54,format=rgb24", "-f", "rawvideo", "-"],
                                       timeout=30, **kw)
                    b_ = r.stdout or b""
                    for i_ in range(0, len(b_) - 2, 3):
                        R_, G_, B_ = b_[i_], b_[i_ + 1], b_[i_ + 2]
                        L_ += 0.299 * R_ + 0.587 * G_ + 0.114 * B_
                        C_ += max(R_, G_, B_) - min(R_, G_, B_)
                        sr += R_; sg_ += G_; sb += B_
                        n_ += 1
                except Exception:
                    pass
            stats.rgb = (sr / n_, sg_ / n_, sb / n_) if n_ else None
            return (L_ / n_, C_ / n_) if n_ else (None, None)
        why = ""
        try:
            l0, c0 = stats("")
            rgb0 = stats.rgb
            l1, c1 = stats(f"lut3d=file='{_ff_escape_path(cube)}',")
            rgb1 = stats.rgb
            if rgb0 and rgb1:            # which way the look turns THIS footage: warm / cool / green / pink / natural
                dr, dg, db = rgb1[0] - rgb0[0], rgb1[1] - rgb0[1], rgb1[2] - rgb0[2]
                rb, gm = dr - db, dg - (dr + db) / 2
                if max(abs(rb), abs(gm)) < 4:
                    tint = "natural"
                elif abs(rb) >= abs(gm):
                    tint = "warm" if rb > 0 else "cool"
                else:
                    tint = "green" if gm > 0 else "pink"
                Engine._LOOK_TINT[ck] = tint
            if l0 is not None and l1 is not None:
                if l1 < l0 * 0.90 and l1 < 150:
                    why = f"darker ({l0:.0f} -> {l1:.0f})"
                elif c1 < c0 * 0.85:
                    why = f"duller colour ({c0:.0f} -> {c1:.0f})"
        except Exception:
            why = ""
        Engine._LOOK_TEST[ck] = why
        return why

    def _lut_look(self, project: Project, filters: list[str], cur: str) -> str:
        """One real LUT look (Facebook photographers' looks, Filmora / CapCut filters) at a natural strength."""
        self._step("colour")
        pool = self._lut_pool(project)
        rej = (self.__dict__.get("_look_reject") or {}).get(self._ls(), set())
        rgp = (self.__dict__.get("_look_reject_grp") or {}).get(self._ls(), set())
        def _grp(p_):
            return re.sub(r"_\d+$", "", p_[5:] if p_.startswith("bank:") else Path(p_).stem)
        pool = [p_ for p_ in pool if ("lut:" + p_) not in rej and _grp(p_) not in rgp] or \
            [p_ for p_ in pool if ("lut:" + p_) not in rej] or pool
        if not pool:
            return self._library_look(project, filters, cur, all_tones=True)
        key = ("look", self._ls())
        lid = self._lib_pick.get(key)
        locked = self._look_lock(project)
        locked = locked if locked.startswith("lut:") else ""
        if lid and lid != locked and not self._bw(project) and lid.startswith("lut:") and Path(lid[4:]).parent.name.lower() == "bw":
            self._lib_pick.pop(key, None)        # a B&W look never on a colour channel (an old pick / plan came back) - 11 Nov 2026
            lid = None
        if locked:                                # 🔒 / 🎨 this Facebook / Filmora / CapCut look (11 Nov 2026)
            lid = locked
            self._lib_pick[key] = lid
            self.log(f"colour {self._lock_why(locked, project)}: " + locked[4:].replace("bank:", "Facebook ").replace("_", " "))
        if lid is None or not lid.startswith("lut:"):
            used = set(self._lib_history().get("looks", []))
            in_video = {v for k, v in self._lib_pick.items() if k[0] in ("look", "look2") and k[1] in self._seed_set() and k != key}
            fresh = [p_ for p_ in pool if ("lut:" + p_) not in used and ("lut:" + p_) not in in_video]
            if not fresh:
                fresh = [p_ for p_ in pool if ("lut:" + p_) not in in_video] or pool      # all used on this channel -> new round
            fresh = [p_[4:] for p_ in self._pair_filter(["lut:" + p_ for p_ in fresh], "look")]
            lr = random.Random(self._ls() ^ 0x7A11)
            fams: dict[str, dict[str, list[str]]] = {}
            for p_ in fresh:      # family (bank / facebook / filmora / capcut), then the page / pack, then a look of it
                fam = "bank" if p_.startswith("bank:") else Path(p_).parent.name.lower()
                grp = re.sub(r"_\d+$", "", p_[5:] if p_.startswith("bank:") else Path(p_).stem)
                fams.setdefault(fam, {}).setdefault(grp, []).append(p_)
            fw = {"bank": 0.45, "facebook": 0.25, "filmora": 0.15, "capcut": 0.15, "bw": 1.0}
            names = sorted(fams)
            fam = lr.choices(names, weights=[fw.get(n, 0.1) for n in names])[0]
            groups = fams[fam]
            lid = "lut:" + lr.choice(groups[lr.choice(sorted(groups))])
            self._lib_pick[key] = lid
        path = lid[4:]
        strong = (getattr(project.render, "colour_strength", "strong") or "strong") == "strong"
        lr = random.Random(self._ls() ^ 0x57E7)
        bank = path.startswith("bank:")
        la = max(0.0, min(1.0, float(getattr(project.render, "look_amount", 0.0) or 0.0)))
        if bank:          # bank looks are already made at a natural level -> used near full
            st = lr.uniform(0.85, 1.0) if strong else lr.uniform(0.60, 0.75)
            if la >= 0.05:
                st = max(0.05, min(1.0, la + lr.uniform(-0.04, 0.04)))     # the channel slider
            try:
                import lookbank
                cube = lookbank.cube_for(self.app_dir, path[5:], round(st, 2))
            except Exception as e:
                self.log(f"bank look failed: {e}")
                cube = None
        else:
            st = lr.uniform(0.62, 0.85) if strong else lr.uniform(0.40, 0.60)
            if la >= 0.05:
                st = max(0.05, min(1.0, la + lr.uniform(-0.04, 0.04)))     # the channel slider
            cube = self.cube_with_strength(path, st) if os.path.exists(path) else None
        if not cube:
            self.log(f"look {Path(path).name} could not be read -> colour library instead")
            self._lib_pick.pop(key, None)
            return self._library_look(project, filters, cur, all_tones=True)
        if self._tone(project) == "bright" and not locked:
            # tried on THIS footage before rendering: a look that makes it darker or duller is swapped (max 5 tries)
            bad = self._look_dulls(cube)
            tries = self.__dict__.setdefault("_look_tries", {})
            if bad and tries.get(key, 0) < 5:
                tries[key] = tries.get(key, 0) + 1
                self.__dict__.setdefault("_look_reject", {}).setdefault(self._ls(), set()).add(lid)
                self.log(f"look {Path(path).name if not bank else path[5:]}: {bad} on this footage -> another look")
                self._lib_pick.pop(key, None)
                return self._lut_look(project, filters, cur)
        # every video of a channel another colour family: not warm, warm, warm ... (the last 2 videos are avoided)
        tint = self.look_tint(cube)
        me = f"|{self._ls()}"
        hist_ = [str(x) for x in self._tint_hist().get(self.channel or "default", [])]
        mine = next((x.split("|")[0] for x in hist_ if x.endswith(me)), None)
        recent = [x.split("|")[0] for x in hist_ if not x.endswith(me)][-2:]
        if mine:
            recent = []                           # resumed / remade video: its colour was chosen before - no re-pick
        tries = self.__dict__.setdefault("_look_tries", {})
        tk_ = ("tint",) + tuple(key)
        if tint and tint in recent and not locked and not self._bw(project) and key not in self.__dict__.get("_tint_done", set()) and tries.get(tk_, 0) < 14:
            tries[tk_] = tries.get(tk_, 0) + 1
            self.__dict__.setdefault("_look_reject", {}).setdefault(self._ls(), set()).add(lid)
            # the whole page / pack goes too: looks of one photographer are mostly the same family -> next try elsewhere
            grp_ = re.sub(r"_\d+$", "", path[5:] if bank else Path(path).stem)
            self.__dict__.setdefault("_look_reject_grp", {}).setdefault(self._ls(), set()).add(grp_)
            self.log(f"look {Path(path).name if not bank else path[5:]}: {tint} again (last videos: {', '.join(recent)}) -> another colour")
            self._lib_pick.pop(key, None)
            return self._lut_look(project, filters, cur)
        self._tint_remember(key, tint)
        ip = "nearest" if project.render.lut_fast else "trilinear"
        filters.append(f"[{cur}]lut3d=file='{_ff_escape_path(cube)}':interp={ip},format=yuv420p[vlk]")
        src = "Facebook reels" if bank else Path(path).parent.name
        src = {"facebook": "Facebook", "capcut": "CapCut", "filmora": "Filmora"}.get(src.lower(), src)
        nm = path[5:].replace("_", " ") if bank else dict(shared_filter_luts(self.app_dir)).get(path, Path(path).stem)
        nm = re.sub(r"^(filmora|capcut)_lut_batch\d+(_s\d+)?\s*", "colour ", nm, flags=re.I)
        nm = f"{src}: {nm} {st * 100:.0f}%" + (f" ({tint})" if tint else "")
        self.recipe["look_used"] = [{"id": lid, "name": nm}]           # the colour pill: use / 🔒 / ★ / ⊘ it (live)
        if getattr(self, "_chapter_seed", None) is not None:
            self.recipe.setdefault("colours", []).append(nm)
        self.recipe["colour"] = nm
        self.log("colour: " + nm)
        return "vlk"

    def _look_lock(self, project: Project) -> str:
        """the channel's locked colour look id when it is still in the library (else '').
        6 Nov 2026: a colour picked by hand for this one video (queue: 🎨 Use this colour) wins over it."""
        fl = (getattr(self, "force_look", None) or "").strip()
        if fl and self._look_ok(fl):
            return fl
        lk = (getattr(project, "lib_look_lock", "") or "").strip()
        if lk and lk not in set(project.lib_look_ban or []) and self._look_ok(lk):
            return lk
        return self._fav_look(project)

    def _fav_look(self, project: Project) -> str:
        """"Use only my ★ colours" (11 Nov 2026): every video gets ONE of the channel's starred colours - library looks,
        Facebook / Filmora / CapCut looks and Filmora recipes alike (it only worked for library looks before).
        The one used least lately comes first; the same one for the whole video."""
        if not getattr(project, "lib_look_fav_only", False):
            return ""
        key = (id(project), self._ls(), tuple(project.lib_look_fav or []))
        fp = getattr(self, "_fav_pick", None)
        if fp and fp[0] == key:
            return fp[1]
        ban = set(project.lib_look_ban or [])
        favs = [x for x in dict.fromkeys(project.lib_look_fav or []) if x not in ban and self._look_ok(x)]
        if favs and not self._bw(project):           # a colour channel never gets a black & white ★ look (15 Nov 2026)
            col = [x for x in favs if not self._is_bw_look(x)]
            if col and len(col) < len(favs):
                self.log(f"colour: {len(favs) - len(col)} starred black & white look(s) left out - this is a colour channel")
            favs = col or favs
        pick = ""
        if favs:
            try:
                h_ = self._lib_history()
                hl, hr = list(h_.get("looks", [])), ["rec:" + str(r) for r in h_.get("recipes", [])]
            except Exception:
                hl, hr = [], []
            last = {x: max([i for i, h in enumerate(hr if x.startswith("rec:") else hl) if h == x] or [-1]) for x in favs}
            rnd = random.Random((self._ls() or 0) ^ 0x5F17)
            rnd.shuffle(favs)
            pick = min(favs, key=lambda x: last[x])           # never used / used longest ago first
        self._fav_pick = (key, pick)
        return pick

    def _is_bw_look(self, lid: str) -> bool:
        """a black & white colour: a look from filters\bw, or one whose name says B&W / noir / monochrome"""
        try:
            if lid.startswith("lut:") and not lid.startswith("lut:bank:"):
                return Path(lid[4:]).parent.name.lower() == "bw" or bool(self.BW_RE.search(Path(lid[4:]).stem))
            if lid.startswith("rec:"):
                r = {r_["id"]: r_ for r_ in self._recipes().get("recipes", [])}.get(lid[4:]) or {}
                return bool(self.BW_RE.search(" ".join(str(x.get("name", x)) if isinstance(x, dict) else str(x) for x in r.get("layers", []))))
            if not lid.startswith("lut:"):
                import looklib
                return bool(self.BW_RE.search(looklib.name_of(lid) or ""))
        except Exception:
            pass
        return False

    def _lock_why(self, lid: str, project: Project) -> str:
        if lid == (getattr(self, "force_look", None) or ""):
            return "picked by hand for this video"
        if lid == (getattr(project, "lib_look_lock", "") or "").strip():
            return "locked for this channel"
        return "one of the picked colours (set / only ★), in turn"

    def _look_ok(self, lid: str) -> bool:
        """a colour id that can still be used: a library look, or (11 Nov 2026) a real look 'lut:bank:<id>' /
        'lut:<file>' (Facebook / Filmora / CapCut) that is still there"""
        try:
            if lid.startswith("rec:"):                   # a Filmora recipe set (11 Nov 2026)
                recs = {r["id"]: r for r in self._recipes().get("recipes", [])}
                return lid[4:] in recs and self._recipe_ok(recs[lid[4:]])
            if lid.startswith("lut:"):
                pth = lid[4:]
                if pth.startswith("bank:"):
                    import lookbank
                    return any(lk["id"] == pth[5:] for lk in lookbank.load(self.app_dir))
                return os.path.exists(pth)
            import looklib
            return any(x["id"] == lid for x in looklib.looks())
        except Exception:
            return False

    def _library_look(self, project: Project, filters: list[str], cur: str, all_tones: bool = False) -> str:
        self._step("colour")
        try:
            import looklib
        except Exception as e:
            self.log(f"look library not available: {e}")
            return cur
        locked = self._look_lock(project)
        if locked.startswith(("lut:", "rec:")):
            locked = ""                          # a Facebook / Filmora look / recipe lock is made by _lut_look / _pick_recipe
        if locked:
            self._lib_pick[("look", self._ls())] = locked
            self._lib_pick.pop(("look2", self._ls()), None)
            self.log(f"colour {self._lock_why(locked, project)}: {looklib.name_of(locked)}")
        fams = [f for f in (project.lib_look_families or []) if f in looklib.FAMILIES] or list(looklib.LIGHT_FAMILIES)
        if all_tones:                            # mix: light groups most of the time, dark ones now and then - never on dark footage
            br = getattr(self, "_mix_br", None)
            side = random.Random(self._ls() ^ 0x51DE).random()
            tone = self._tone(project)
            if tone == "bright":
                fams = list(looklib.LIGHT_FAMILIES)
            elif tone == "moody":
                fams = list(looklib.DARK_FAMILIES) if (br is None or br >= 0.30) else list(looklib.LIGHT_FAMILIES)
            else:
                fams = list(looklib.DARK_FAMILIES) if (side >= 0.65 and (br is None or br >= 0.30)) else list(looklib.LIGHT_FAMILIES)
        ban = set(project.lib_look_ban)
        pool = [lk["id"] for lk in looklib.looks() if lk["family"] in fams and lk["id"] not in ban]
        favs = [x for x in project.lib_look_fav if x not in ban]
        if project.lib_look_fav_only and favs:
            pool = favs
        if not pool:
            return cur
        key = ("look", self._ls())
        lid = self._lib_pick.get(key)
        chapters = getattr(self, "_chapter_seed", None) is not None
        if chapters or int(project.render.colour_layers or 1) >= 2:
            # this video's other chapters / layers count as used too -> no colour twice in one video
            in_video = {v for k, v in self._lib_pick.items() if k[0] in ("look", "look2") and k[1] in self._seed_set() and k != key}
        else:
            in_video = set()
        if lid is None:
            used = set(self._lib_history().get("looks", [])) | in_video
            lr = random.Random(self._ls() ^ 0x10C5)
            fresh = [x for x in pool if x not in used]
            fresh = self._pair_filter(fresh, "look")
            o_tones, _ = self._others_on_footage()
            if fresh and o_tones:
                low = min(o_tones.get(x.split("|")[0], 0) for x in fresh)       # least used colour group on this footage
                diff = [x for x in fresh if o_tones.get(x.split("|")[0], 0) == low]
            else:
                diff = fresh
            if diff:
                fresh = diff                     # this footage looks different from every other channel's video
            if not fresh:
                # every colour look used once on this channel -> a NEW ROUND starts (22 Oct 2026: rotate, never stop)
                keep_ = min(300, len(pool) // 3)
                hist = list(self._lib_history().get("looks", []))
                recent = set(hist[-keep_:]) if keep_ else set()
                fresh = [x for x in pool if x not in in_video and x not in recent] or [x for x in pool if x not in in_video] or pool
                if self._remember_lib and not chapters:
                    self._new_round = set(getattr(self, "_new_round", set())) | {"looks"}
                    self._round_keep = {**getattr(self, "_round_keep", {}), "looks": keep_}
                    self.log(f"all {len(pool)} colour looks used once on '{self.channel}' -> new round starts")
            # pick the colour GROUP first, then a look of it (groups with many looks don't win every time)
            tones: dict[str, list[str]] = {}
            for x in fresh:
                tones.setdefault(x.split("|")[0], []).append(x)
            prev = getattr(self, "_prev_tone", None)
            tk = [t for t in sorted(tones) if t != prev] or sorted(tones)
            lid = lr.choice(tones[lr.choice(tk)])
            self._prev_tone = lid.split("|")[0]
            self._lib_pick[key] = lid
            if self._remember_lib:
                self._lib_remember("looks", lid, min(600, len(pool) // 2))
        lid2 = None
        if int(project.render.colour_layers or 1) >= 2 and hasattr(looklib, "cube_pair") and not locked:
            k2 = ("look2", self._ls())
            lid2 = self._lib_pick.get(k2)
            if lid2 is None:
                used = set(self._lib_history().get("looks", [])) | {v for k, v in self._lib_pick.items()
                                                                    if k[0] in ("look", "look2") and k[1] in self._seed_set()}
                t1 = lid.split("|")[0]
                cand = [x for x in pool if x not in used and x.split("|")[0] != t1] or \
                       [x for x in pool if x.split("|")[0] != t1]
                luts = [("lut:" + p_) for p_, _n in shared_filter_luts(self.app_dir)
                        if (self._tone(project) != "bright" or self._cube_dl(p_) >= -1.5) and Path(p_).parent.name.lower() != "bw"]
                luts = [x for x in luts if x not in used and x not in ban]
                r2 = random.Random(self._ls() ^ 0x2C01)
                if luts and getattr(project, "lib_mix_own", True) and r2.random() < 0.5:
                    lid2 = r2.choice(luts)                   # a colour filter from Filmora / CapCut on top
                    self._lib_pick[k2] = lid2
                elif cand:
                    lid2 = r2.choice(cand)
                    self._lib_pick[k2] = lid2
        try:
            strong = (getattr(project.render, "colour_strength", "strong") or "strong") == "strong"
            cube2 = None
            if lid2 and lid2.startswith("lut:"):
                cube2 = lid2[4:] if os.path.exists(lid2[4:]) else None
                cube = looklib.cube(lid, str(self.app_dir / "cache" / "looks"), strong=strong)
            elif lid2:
                cube = looklib.cube_pair(lid, lid2, str(self.app_dir / "cache" / "looks"), strong=strong)
            else:
                cube = looklib.cube(lid, str(self.app_dir / "cache" / "looks"), strong=strong)
        except Exception as e:
            self.log(f"look {lid} failed: {e}")
            return cur
        ip = "nearest" if project.render.lut_fast else "trilinear"
        if cube2:
            filters.append(f"[{cur}]lut3d=file='{_ff_escape_path(cube)}':interp={ip},"
                           f"lut3d=file='{_ff_escape_path(cube2)}':interp={ip},format=yuv420p[vlk]")
            n2 = dict(shared_filter_luts(self.app_dir)).get(cube2, Path(cube2).stem)
            src = {"capcut": "CapCut", "filmora": "Filmora"}.get(Path(cube2).parent.name.lower(), Path(cube2).parent.name)
            n2 = re.sub(r"^(filmora|capcut)_lut_batch\d+(_s\d+)?\s*", "colour ", n2, flags=re.I)
            nm = "Soft look: " + looklib.name_of(lid) + f" + {src} " + n2
        else:
            filters.append(f"[{cur}]lut3d=file='{_ff_escape_path(cube)}':interp={ip},format=yuv420p[vlk]")
            nm = "Soft look: " + looklib.name_of(lid) + (" + " + looklib.name_of(lid2) + " (soft)" if lid2 else "")
        if chapters:
            self.recipe.setdefault("colours", []).append(nm)
            self.recipe["colour"] = f"{len(self.recipe['colours'])} colour changes"
        else:
            self.recipe["colour"] = nm
        self.log("colour: " + nm)
        return "vlk"

    # ---- Filmora recipes: the exact colour + effect sets of Arjun's Filmora project (recipes\recipes.json)
    def _recipes(self) -> dict:
        p = self.app_dir / "recipes" / "recipes.json"
        try:
            mt = p.stat().st_mtime
        except OSError:
            return {}
        c = getattr(self, "_recipes_cache", None)
        if c and c[0] == mt:
            return c[1]
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            self.log(f"recipes.json unreadable: {e}")
            return {}
        self._recipes_cache = (mt, d)
        return d

    def recipe_pool(self, project: Project) -> list[str]:
        d = self._recipes()
        ban = set(project.recipe_ban or [])
        bw = self._bw(project)
        ban |= {x[4:] for x in (project.lib_look_ban or []) if str(x).startswith("rec:")}      # ⊘ never on this channel
        hill_only = bw and getattr(project.render, "hill_sets_only", False)
        return [r["id"] for r in d.get("recipes", []) if r["id"] not in ban
                and (not hill_only or str(r.get("src", "")).startswith("HILL"))
                and ((bw and self._bw_recipe(r)) or (not bw and not self._oldfilm_recipe(r)))]

    def _pick_recipe(self, project: Project) -> Optional[dict]:
        d = self._recipes()
        recs = {r["id"]: r for r in d.get("recipes", [])}
        pool = [x for x in self.recipe_pool(project) if self._recipe_ok(recs[x])]
        if getattr(self, "_mix_kind", None) and (getattr(self, "_mix_br", None) or 1.0) < 0.30:
            light = [x for x in pool if float(recs[x].get("dim_pct") or 0) <= 20]      # dark footage: no heavy black layer
            pool = light or pool
        lk_ = self._look_lock(project)
        if not pool and not (lk_.startswith("rec:") and lk_[4:] in recs):
            return None
        key = ("recipe", self._ls())
        rid = self._lib_pick.get(key)
        if lk_.startswith("rec:") and lk_[4:] in recs:      # 🔒 / 🎨 this Filmora recipe (11 Nov 2026)
            rid = lk_[4:]
            self._lib_pick[key] = rid
            self.log(f"Filmora recipe {self._lock_why(lk_, project)}: " + rid)
        if rid is None or rid not in recs:
            in_video = {v for k, v in self._lib_pick.items() if k[0] == "recipe" and k[1] in self._seed_set() and k != key}
            h = self._lib_history()
            used = set(h.get("recipes", [])) | in_video
            fresh = [x for x in pool if x not in used]
            if not fresh:                                  # every recipe used on this channel -> new round
                fresh = [x for x in pool if x not in in_video and x != h.get("recipe_last")] or pool
            fresh = self._pair_filter(fresh, "look")
            fav_ = [x for x in fresh if "rec:" + x in set(project.lib_look_fav or [])]
            if fav_ and random.Random(self._ls() ^ 0xFA5).random() < 0.5:
                fresh = fav_                              # ★ starred recipes come up more often
            o_tones, _ = self._others_on_footage()          # same footage on other channels -> another recipe
            if o_tones:
                low = min(o_tones.get("R:" + x, 0) for x in fresh)
                fresh = [x for x in fresh if o_tones.get("R:" + x, 0) == low]
            rid = random.Random(self._ls() ^ 0xF11A).choice(sorted(fresh))
            self._lib_pick[key] = rid
        return recs[rid]

    def _recipe_ok(self, r: dict) -> bool:
        base_ = self.app_dir / "recipes"
        return all((op.get("file") is None) or (base_ / op["file"]).exists() for op in r.get("ops", []))

    def _bright_cube(self, path: str) -> tuple[str, float]:
        """Bright mode: a Filmora set's .cube has its black layer (34-61 %) baked in, so it darkens the whole video.
        The same colour without the darkening: the cube with a brightness lift baked on top, the lift found so the
        grey line keeps its brightness (mean L* change about 0).  -> (cube path, lift)  (cached on disk)"""
        dl = self._cube_dl(path)
        if dl >= -2.0:
            return path, 1.0
        lo, hi, best = 1.0, 2.2, (path, 1.0, dl)
        for _ in range(7):
            g = (lo + hi) / 2.0
            inv = 1.0 / g
            bk = self._bake_lut(f"lut3d=file='{_ff_escape_path(path)}':interp=trilinear",
                                [f"colorlevels=rimax={inv:.4f}:gimax={inv:.4f}:bimax={inv:.4f}"], size_level=8)
            if not bk:
                break
            d2 = self._cube_dl(bk)
            if abs(d2 + 0.5) < abs(best[2] + 0.5):
                best = (bk, g, d2)
            if d2 < -0.5:
                lo = g
            else:
                hi = g
            if abs(d2 + 0.5) < 0.6:
                break
        return best[0], best[1]

    def _filmora_recipe(self, project: Project, args: list[str], filters: list[str], cur: str, idx: int) -> tuple[str, int]:
        """Apply one Filmora recipe: black layer + Filmora filters (folded into one exact LUT) + Filmora overlays."""
        self._step("colour")
        r = self._pick_recipe(project)
        if not r:
            self.log("Filmora recipes not found (recipes folder) -> no colour")
            return cur, idx
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        base_ = self.app_dir / "recipes"
        ip = "nearest" if rs.lut_fast else "trilinear"
        off = float(getattr(self, "_effect_offset", 0.0) or 0.0)
        defer = bool(getattr(self, "_author_defer", False))
        last_cube = max([j for j, op in enumerate(r["ops"]) if op.get("op") in ("cube", "awb")] or [-1])
        self._recipe_rest = []
        for j, op in enumerate(r["ops"]):
            kind = op["op"]
            tag = f"rc{j}"
            if defer and j > last_cube:
                self._recipe_rest.append((j, op))     # applied after the author image (effects over the photo)
                continue
            if kind == "cube":
                cp_ = str(base_ / op["file"])
                if self._tone(project) == "bright":
                    cp_, g_ = self._bright_cube(cp_)
                    if g_ > 1.01:
                        self.log(f"recipe {r['id']}: its black layer taken off (bright mode) - colour kept, x{g_:.2f} light")
                        self.recipe["darken"] = "0% (bright mode)"
                filters.append(f"[{cur}]lut3d=file='{_ff_escape_path(cp_)}':interp={ip},format=yuv420p[{tag}]")
                self._gs("lut", len(filters) - 1, len(filters), cube=cp_)
            elif kind == "awb":
                al = float(op.get("alpha", 1.0))
                filters.append(f"[{cur}]split[{tag}a][{tag}b]")
                filters.append(f"[{tag}b]format=gbrpf32le,grayworld,format=yuv420p[{tag}g]")
                filters.append(f"[{tag}a][{tag}g]blend=all_mode=normal:all_opacity={al:.3f},format=yuv420p[{tag}]")
            elif kind in ("ovl", "add", "mul", "ovr"):
                if not getattr(rs, "effects_on", True):
                    continue                        # colour only: the recipe's colour, not its overlays
                fp = str(base_ / op["file"])
                pre = self._loop_in(args, fp, off)
                al = max(0.0, min(1.0, float(op.get("alpha", 1.0))))
                if float(getattr(rs, "fx_cap", 0) or 0) > 0:     # 26 Dec 2026: light-effect cap for the look's overlays
                    al = min(al, float(rs.fx_cap))
                if kind == "ovl":         # colour on top half, alpha (grey) on bottom half
                    filters.append(f"[{idx}:v]{pre}fps={F},split[{tag}c][{tag}m]")
                    filters.append(f"[{tag}c]crop=iw:ih/2:0:0,scale={W}:{H},format=gbrp[{tag}cc]")
                    filters.append(f"[{tag}m]crop=iw:ih/2:0:ih/2,scale={W}:{H},format=gray[{tag}mm]")
                    filters.append(f"[{tag}cc][{tag}mm]alphamerge,format=rgba{_aa(al)}[{tag}o]")
                    filters.append(f"[{cur}][{tag}o]overlay=0:0:shortest=1:format=auto,format=yuv420p[{tag}]")
                    self._gs("fx_alpha", len(filters) - 5, len(filters), input=idx, src="stack", chain=f"[{idx}:v]{pre}fps={F}",
                             amul=al)
                else:                     # plain clip + blend: add = screen (light on black), mul = multiply, ovr = overlay
                    bm = {"add": "screen", "mul": "multiply", "ovr": "overlay"}[kind]
                    filters.append(f"[{idx}:v]{pre}fps={F},scale={W}:{H},format=gbrp[{tag}f]")
                    filters.append(f"[{cur}]format=gbrp[{tag}b]")
                    filters.append(f"[{tag}b][{tag}f]blend=all_mode={bm}:all_opacity={al:.3f}:shortest=1,format=yuv420p[{tag}]")
                    self._gs("fx_blend", len(filters) - 3, len(filters), input=idx, src="yuv", chain=f"[{idx}:v]{pre}fps={F},scale={W}:{H}",
                             mode=bm, opacity=al, gain=1.0)
                idx += 1
            else:
                continue
            cur = tag
        self._recipe_has_ovl = any(op.get("op") in ("ovl", "add", "mul", "ovr") for op in r.get("ops", [])) and \
            getattr(rs, "effects_on", True)
        nm = f"Filmora recipe {r['id']}: " + " + ".join(r.get("layers", []))
        if getattr(self, "_chapter_seed", None) is not None:
            self.recipe.setdefault("colours", []).append(nm)
        self.recipe["colour"] = nm
        self.recipe["look_used"] = [{"id": "rec:" + r["id"], "name": nm}]    # the colour pill: use / 🔒 / ★ / ⊘ it
        self.recipe.setdefault("darken", f"{r.get('dim_pct', 0):.0f}%")
        self.log("recipe: " + nm)
        return cur, idx

    def _recipe_rest_apply(self, project: Project, args: list[str], filters: list[str], cur: str, idx: int) -> tuple[str, int]:
        """the Filmora recipe's overlays that sit above its colour - put on after the author image"""
        rest = list(getattr(self, "_recipe_rest", []) or [])
        self._recipe_rest = []
        if not rest or not getattr(project.render, "effects_on", True):
            return cur, idx
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        base_ = self.app_dir / "recipes"
        off = float(getattr(self, "_effect_offset", 0.0) or 0.0)
        for j, op in rest:
            kind = op["op"]
            tag = f"rc{j}"
            if kind not in ("ovl", "add", "mul", "ovr"):
                continue
            fp = str(base_ / op["file"])
            pre = self._loop_in(args, fp, off)
            al = max(0.0, min(1.0, float(op.get("alpha", 1.0))))
            if float(getattr(rs, "fx_cap", 0) or 0) > 0:         # 26 Dec 2026: light-effect cap for the look's overlays
                al = min(al, float(rs.fx_cap))
            if kind == "ovl":
                filters.append(f"[{idx}:v]{pre}fps={F},split[{tag}c][{tag}m]")
                filters.append(f"[{tag}c]crop=iw:ih/2:0:0,scale={W}:{H},format=gbrp[{tag}cc]")
                filters.append(f"[{tag}m]crop=iw:ih/2:0:ih/2,scale={W}:{H},format=gray[{tag}mm]")
                filters.append(f"[{tag}cc][{tag}mm]alphamerge,format=rgba{_aa(al)}[{tag}o]")
                filters.append(f"[{cur}][{tag}o]overlay=0:0:shortest=1:format=auto,format=yuv420p[{tag}]")
                self._gs("fx_alpha", len(filters) - 5, len(filters), input=idx, src="stack", chain=f"[{idx}:v]{pre}fps={F}",
                         amul=al)
            else:
                bm = {"add": "screen", "mul": "multiply", "ovr": "overlay"}[kind]
                filters.append(f"[{idx}:v]{pre}fps={F},scale={W}:{H},format=gbrp[{tag}f]")
                filters.append(f"[{cur}]format=gbrp[{tag}b]")
                filters.append(f"[{tag}b][{tag}f]blend=all_mode={bm}:all_opacity={al:.3f}:shortest=1,format=yuv420p[{tag}]")
                self._gs("fx_blend", len(filters) - 3, len(filters), input=idx, src="yuv", chain=f"[{idx}:v]{pre}fps={F},scale={W}:{H}",
                         mode=bm, opacity=al, gain=1.0)
            idx += 1
            cur = tag
        return cur, idx

    def _fix_timestamps(self, video: str, dur: float) -> str:
        """Video Maker files (131.mp4 .. 149.mp4, 22 Oct 2026): after ~9:16 every picture frame has a time step of
        1/90000 s - all 81 remaining minutes of picture squeezed into 1.6 s.  The frames are all there, only their
        times are wrong: ffmpeg saw the picture end at 9:17 (parts 2-6 found no frame, the GPU pass 'stopped',
        QC 'picture ends at 9:17').  Fixed here without re-encoding: the picture is copied with every frame's
        time set from its number (frame N at N/fps) - a few seconds to a minute, kept in the job folder."""
        try:
            p = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=duration,nb_frames,r_frame_rate,has_b_frames", "-of", "default=nw=1", video],
                               timeout=60, **_popen_kwargs())
            info = dict(l.split("=", 1) for l in (p.stdout or "").splitlines() if "=" in l)
            vd = float(info.get("duration", "0") or 0) if info.get("duration", "N/A") != "N/A" else 0.0
            nf = int(info.get("nb_frames", "0") or 0) if info.get("nb_frames", "N/A").isdigit() else 0
            a_, b_ = (info.get("r_frame_rate", "0/1") + "/1").split("/")[:2]
            fps = float(a_) / float(b_ or 1) if float(b_ or 1) else 0.0
            bf = info.get("has_b_frames", "0") not in ("0", "", "N/A")
            if not (vd > 0 and nf > 0 and fps > 0):
                return video
            real = nf / fps
            if vd > dur * 0.9:
                return video                      # picture times fine
            if abs(real - dur) > max(3.0, dur * 0.02) or bf:
                raise RuntimeError(f"this video file is broken: the picture is {fmt_time(vd)} ({nf} frames) but the "
                                   f"video is {fmt_time(dur)}. Make the video again in Video Maker. "
                                   f"(Video file bigreko chha - Video Maker bata feri banaunus.)")
            d, _own = self._work_dir("src")
            out = os.path.join(d, "picture_fixed.mp4")
            stamp = out + ".txt"
            key = f"{video}|{os.path.getsize(video)}|{nf}|{fps}"
            if os.path.exists(out) and os.path.exists(stamp) and open(stamp, encoding="utf-8").read() == key:
                self.log("picture times already fixed (kept from before)")
                return out
            self.log(f"this video's picture times are broken (the picture says {fmt_time(vd)}, it has {nf} frames = "
                     f"{fmt_time(real)}) -> fixing the times once (copy, no re-encode)")
            step = 90000.0 / fps
            self._step("footage")
            self._run(["-i", video, "-map", "0:v:0", "-an", "-c", "copy", "-bsf:v",
                       f"setts=ts=N*{step:.6f}:duration={step:.6f}", "-video_track_timescale", "90000",
                       "-movflags", "+faststart", out], dur, "footage")
            vd2 = media_duration(self.ffprobe, out)
            if abs(vd2 - real) > 2.0:
                raise RuntimeError(f"this video file is broken: its picture stops at {fmt_time(vd)} but the video is "
                                   f"{fmt_time(dur)}, and the time fix did not work ({fmt_time(vd2)}). Make the video again "
                                   f"in Video Maker. (Video file bigreko chha - Video Maker bata feri banaunus.)")
            with open(stamp, "w", encoding="utf-8") as fh:
                fh.write(key)
            self.log(f"picture times fixed: {fmt_time(vd2)} - now like a normal video (parts + GPU)")
            return out
        except RuntimeError:
            raise
        except Exception as e:
            self.log(f"picture time check failed ({e}) - the video is used as it is")
            return video

    def _cut_source(self, video: str, dur: float, parts: int, rs=None) -> tuple[list, list]:
        """An old video cut into 'parts' pieces at keyframes (stream copy, ~1 min for 3 GB; kept in the job folder so a
        Resume reuses them).  -> (segs, bounds): one segment per piece starting at 0, and the pieces' cumulative times.
        A file with too few keyframes gives fewer pieces (even one) - then fewer parts."""
        d, _own = self._work_dir("src")
        lst = os.path.join(d, "src.csv")
        pat = os.path.join(d, "src%02d.mp4")
        want = ",".join(f"{dur * i / parts:.3f}" for i in range(1, parts))
        stamp = os.path.join(d, "src.txt")
        key = f"{video}|{os.path.getsize(video) if os.path.exists(video) else 0}|{parts}|{want}"
        have = []
        try:
            if os.path.exists(lst) and os.path.exists(stamp) and open(stamp, encoding="utf-8").read() in (key, key + "|kf"):
                for ln in open(lst, encoding="utf-8").read().splitlines():
                    fn = ln.split(",")[0].strip()
                    fp = fn if os.path.isabs(fn) else os.path.join(d, fn)
                    if fn and os.path.exists(fp) and os.path.getsize(fp) > 0:
                        have.append(fp)
                    else:
                        have = []
                        break
        except Exception:
            have = []
        if have:
            self.log(f"video already cut into {len(have)} pieces (kept from before)")
        else:
            self._step("footage")
            self.log(f"cutting the video into {parts} pieces at keyframes (copy, no re-encode) - every part then starts at 0")
            for f_ in glob.glob(os.path.join(d, "src*.mp4")) + [lst, stamp]:
                try:
                    os.remove(f_)
                except OSError:
                    pass
            cmd = ["-i", video, "-map", "0:v:0", "-c:v", "copy", "-an", "-f", "segment", "-segment_times", want,
                   "-reset_timestamps", "1", "-segment_list", lst, "-segment_list_type", "csv", "-segment_format", "mp4",
                   "-movflags", "+faststart", pat]
            self._run(cmd, dur, "footage")
            have = []
            for ln in open(lst, encoding="utf-8").read().splitlines():
                fn = ln.split(",")[0].strip()
                fp = fn if os.path.isabs(fn) else os.path.join(d, fn)
                if fn and os.path.exists(fp) and os.path.getsize(fp) > 0:
                    have.append(fp)
            with open(stamp, "w", encoding="utf-8") as fh:
                fh.write(key)
        segs, bounds, t = [], [0.0], 0.0
        for fp in have:
            L = media_duration(self.ffprobe, fp)
            if L <= 0.05:
                continue
            segs.append({"path": fp, "start": 0.0, "length": L, "is_image": False})
            t += L
            bounds.append(t)
        if segs:
            # the pieces' total is the video (copy): tiny container rounding is put on the last piece
            diff = dur - t
            if abs(diff) < 1.0:
                segs[-1]["length"] += diff
                bounds[-1] = dur
            self.log("pieces: " + ", ".join(fmt_time(b_) for b_ in bounds[1:-1]) + f" ({len(segs)})" if len(segs) > 1
                     else "the video has too few keyframes to cut -> one part")
        return segs, bounds

    def _long_loop(self, path: str) -> str:
        """A clip shorter than 6 s (the 1 s '8MM DIRT FILM GRAIN' of the Napoleon Hill sets) is joined to itself into a
        ~30 s copy once (stream copy, cache\\loops).  -stream_loop re-opened the 1 s file 30 times a second of video:
        that alone made a render about 2x slower."""
        try:
            L = self.duration(path) or 0.0
            if L <= 0 or L >= 6.0 or not os.path.isfile(path):
                return path
            st_ = os.stat(path)
            h = zlib.crc32(f"{path}|{st_.st_size}|{int(st_.st_mtime)}".encode()) & 0xFFFFFFFF
            d = self.app_dir / "cache" / "loops"
            d.mkdir(parents=True, exist_ok=True)
            out = d / f"{Path(path).stem[:40]}_{h:08x}{Path(path).suffix.lower() or '.mp4'}"
            if out.exists() and out.stat().st_size > 0:
                return str(out)
            n = max(1, int(math.ceil(30.0 / L)) - 1)
            tmp = str(out) + ".tmp" + out.suffix
            p = subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-nostdin", "-v", "error", "-stream_loop", str(n), "-i", path,
                                "-map", "0:v:0", "-c", "copy", tmp], timeout=120, **_popen_kwargs())
            if p.returncode == 0 and os.path.exists(tmp) and (media_duration(self.ffprobe, tmp) or 0) > L * 1.5:
                os.replace(tmp, out)
                self.log(f"short clip {Path(path).name} ({L:.1f} s) made into a {media_duration(self.ffprobe, str(out)):.0f} s loop once - faster")
                return str(out)
            try:
                os.remove(tmp)
            except OSError:
                pass
        except Exception as e:
            self.log(f"short clip loop not made ({e}) - used as it is")
        return path

    def _loop_in(self, args: list, path: str, off: float, spd: float = 1.0) -> str:
        """A looped clip (effect / Filmora overlay / author clip) that has to start 'off' seconds into its loop -
        part 2.. of a parallel render.  The input is looped whole; the offset is cut in the filter (trim).
        Before, the offset was '-ss' on the looped input: with the 1-second '8MM DIRT FILM GRAIN' clip of the
        Napoleon Hill sets ffmpeg then never produced a frame (parts 2-6 'no progress', 22 Oct 2026).
        Returns the filter prefix ("trim=...,setpts=PTS-STARTPTS," or "")."""
        path = self._long_loop(path)
        args += ["-stream_loop", "-1", "-i", path]
        if off > 0:
            L = self.duration(path) or 1.0
            o = (off * spd) % L
            if o > 0.001 and L - o > 0.04:
                return f"trim=start={o:.3f},setpts=PTS-STARTPTS,"
        return ""

    # ---- author image (22 Oct 2026)
    AUTHOR_EXT = (".png", ".webp", ".jpg", ".jpeg")

    def _author_on(self, project: Project) -> bool:
        a = getattr(project, "author", None)
        return bool(a and a.enabled and a.folder and os.path.isdir(a.folder))

    def _author_pick(self, project: Project) -> Optional[str]:
        """a different photo every video; every photo once before any comes again (then a new round)"""
        a = project.author
        skip = {str(x).lower() for x in (getattr(a, "skip", None) or [])}
        try:
            sub = getattr(a, "subfolders", False)
            if isinstance(sub, (list, tuple)) and sub:        # only these sub folders (+ the folder itself)
                dirs = [a.folder] + [str(Path(a.folder) / str(d)) for d in sub]
                files = sorted(str(Path(d) / f) for d in dirs if os.path.isdir(d) for f in os.listdir(d)
                               if f.lower().endswith(self.AUTHOR_EXT) and f.lower() not in skip)
            elif sub:
                files = sorted(str(Path(r_) / f) for r_, _d, fs in os.walk(a.folder) for f in fs
                               if f.lower().endswith(self.AUTHOR_EXT) and f.lower() not in skip)
            else:
                files = sorted(str(Path(a.folder) / f) for f in os.listdir(a.folder)
                               if f.lower().endswith(self.AUTHOR_EXT) and f.lower() not in skip)
        except OSError:
            files = []
        if files and getattr(a, "mode", "auto") == "frame" and getattr(a, "auto_fit", True):
            try:                                   # photos with a chopped head can't be placed like his -> out
                import hill_layer
                placed = set()
                for d in dict.fromkeys([a.folder] + [os.path.dirname(f) for f in files]):
                    pj = os.path.join(d, "positions.json")
                    if os.path.exists(pj):
                        placed |= set(json.load(open(pj, encoding="utf-8")).keys())
                keep = [f for f in files if os.path.basename(f) in placed or not hill_layer.head_cut(f)]
                files = keep or files
            except Exception:
                pass
        if not files:
            return None
        key = ("author", self._video_seed)
        got = self._lib_pick.get(key)
        if got and got in files:
            return got
        hist = list(self._lib_history().get("authors", []))
        used = set(hist)
        fresh = [f for f in files if f not in used]
        if not fresh:                          # all used -> new round (the last few stay out for a while)
            keep = min(50, len(files) // 3)
            recent = set(hist[-keep:]) if keep else set()
            fresh = [f for f in files if f not in recent] or files
            if self._remember_lib:
                self._new_round = set(getattr(self, "_new_round", set())) | {"authors"}
                self._round_keep = {**getattr(self, "_round_keep", {}), "authors": keep}
                self.log(f"all {len(files)} author photos used once on '{self.channel}' -> new round starts")
        pick = random.Random((self._video_seed or 0) ^ 0xA07).choice(fresh)
        self._lib_pick[key] = pick
        return pick

    def _author_clip(self, project: Project, png: str) -> Optional[str]:
        """the photo placed on a transparent picture (soft edges, optional slow zoom) as a stacked clip:
        colour on the top half, alpha on the bottom half - the same kind of clip as the Filmora overlays"""
        a = project.author
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        try:
            st = os.stat(png)
        except OSError:
            return None
        ftf = self._author_frame_tf(a, png) if getattr(a, "mode", "auto") == "frame" else None
        sig = json.dumps([os.path.abspath(png), st.st_size, int(st.st_mtime), W, H, F, a.side, round(a.height_pct, 2),
                          round(a.edge_pct, 2), a.bottom, round(a.soft_edge, 3), a.bw,
                          a.zoom and not self._preview_still, round(a.zoom_seconds, 1),
                          round(float(a.x_pct), 2), round(float(a.y_pct), 2)] + ([list(ftf)] if ftf else []) +
                         ([getattr(a, "flip", "no"), list(self._au_ref or []) if getattr(a, "match", False) else None,
                           round(float(getattr(a, "match_k", 0.22)), 3)]
                          if (getattr(a, "flip", "no") != "no" or getattr(a, "match", False)) else []))
        cdir = self.app_dir / "cache" / "author"
        cdir.mkdir(parents=True, exist_ok=True)
        out = cdir / f"au2_{zlib.crc32(sig.encode()):08x}.mp4"
        if out.exists() and out.stat().st_size > 1000:
            return str(out)
        import numpy as np
        from PIL import Image, ImageFilter
        if ftf:                                               # full-canvas photo placed like Filmora (Hill)
            import hill_layer
            im = hill_layer.frame_canvas(png, W, H, *ftf)
            w, h = W, H
        else:
            im = Image.open(png)
            im = im.convert("RGBA")
            bb = im.getchannel("A").getbbox()                     # trim empty borders of a cut-out
            if bb:
                im = im.crop(bb)
            fl = getattr(a, "flip", "no")
            if fl == "yes" or (fl == "right" and a.side == "right"):   # face the text
                im = im.transpose(Image.FLIP_LEFT_RIGHT)
            h = max(16, int(round(H * max(10.0, min(100.0, float(a.height_pct))) / 100.0)))
            w = max(16, int(round(im.width * h / im.height)))
            if w > W:
                w = W
                h = max(16, int(round(im.height * w / im.width)))
            im = im.resize((w, h), Image.LANCZOS)
        rgb = np.asarray(im.convert("RGB")).astype(np.float32)
        al = np.asarray(im.getchannel("A")).astype(np.float32) / 255.0
        if a.bw:
            g = rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114
            rgb = np.repeat(g[..., None], 3, -1)
        ref = getattr(self, "_au_ref", None)
        if getattr(a, "match", False) and ref and not a.bw:   # same colour world as the footage, author stays real
            wsum = al.sum() + 1e-6
            m = (rgb * al[..., None]).reshape(-1, 3).sum(0) / wsum
            k_ = max(0.0, min(0.6, float(getattr(a, "match_k", 0.22))))
            ref_ = np.array(ref, np.float32) * 1.6       # footage gets darker later; the photo stays a touch brighter
            rgb = np.clip(rgb * (ref_ / np.maximum(m, 1.0)) ** k_, 0, 255)
            self.recipe["author_match"] = f"k {k_:.2f}"
        se = max(0.0, min(1.0, float(a.soft_edge)))
        if se > 0.001:
            r = max(1.0, se * 0.06 * min(w, h))
            pad = int(r * 3) + 2
            src = np.pad(al, ((pad, pad), (pad, pad)), mode="constant")
            if a.bottom:                                      # the bottom edge stays solid (it touches the frame)
                src[pad + h:, pad:pad + w] = al[-1:, :]
            m = Image.fromarray((src * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(r))
            m = np.asarray(m).astype(np.float32)[pad:pad + h, pad:pad + w] / 255.0
            al = al * np.clip((m - 0.5) * 2.0, 0.0, 1.0)
        ex = max(0.0, min(40.0, float(a.edge_pct))) / 100.0 * W
        if a.side == "right":
            x0 = W - ex - w
        elif a.side == "center":
            x0 = (W - w) / 2.0
        else:
            x0 = ex
        y0 = (H - h) if a.bottom else (H - h) / 2.0
        if float(a.x_pct) >= 0 and float(a.y_pct) >= 0:           # placed by hand, like a logo
            x0 = float(a.x_pct) / 100.0 * W - w / 2.0
            y0 = float(a.y_pct) / 100.0 * H - h / 2.0
        if ftf:                                               # the canvas already IS the whole picture
            x0, y0 = 0.0, 0.0
        ax, ay = x0 + w / 2.0, y0 + h                         # zoom anchor: bottom middle of the photo
        prem = np.dstack([rgb * al[..., None], al * 255.0]).astype(np.float32)   # premultiplied (no dark fringe)
        src_img = [Image.fromarray(np.clip(prem[..., c], 0, 255).astype(np.uint8)) for c in range(4)]
        zoom = bool(a.zoom) and not self._preview_still
        T = max(8.0, float(a.zoom_seconds or 40.0))
        n = int(round(T * F)) if zoom else 1
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{W}x{2 * H}", "-r", str(F), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "15",
               "-pix_fmt", "yuvj420p", "-color_range", "pc", "-g", str(max(1, n)), str(out) + ".tmp.mp4"]
        kw = _popen_kwargs()
        for k_ in ("text", "encoding", "errors", "capture_output", "stdout", "stderr"):
            kw.pop(k_, None)
        pr = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)
        try:
            for i in range(n):
                s_ = 1.0 + 0.03 * (1 - math.cos(2 * math.pi * i / max(1, n))) / 2.0 if zoom else 1.0
                # output pixel (X, Y) shows source pixel ((X - ax)/s + ax - x0, (Y - ay)/s + ay - y0)
                ow, oh = int(math.ceil(w * 1.031)) + 4, int(math.ceil(h * 1.031)) + 4
                bx0 = int(math.floor(ax - ow / 2.0))
                by0 = int(math.floor(ay - oh))
                dat = (1 / s_, 0, (bx0 - ax) / s_ + ax - x0, 0, 1 / s_, (by0 - ay) / s_ + ay - y0)
                ch = [np.asarray(c.transform((ow, oh), Image.AFFINE, dat, resample=Image.BICUBIC)).astype(np.float32)
                      for c in src_img]
                A = np.clip(ch[3], 0, 255) / 255.0
                col = np.stack([np.where(A > 1e-4, ch[c] / np.maximum(A, 1e-4), 0) for c in range(3)], -1)
                frame = np.zeros((2 * H, W, 3), np.uint8)
                X0, Y0 = max(0, bx0), max(0, by0)
                X1, Y1 = min(W, bx0 + ow), min(H, by0 + oh)
                if X1 > X0 and Y1 > Y0:
                    sx, sy = X0 - bx0, Y0 - by0
                    reg = col[sy:sy + (Y1 - Y0), sx:sx + (X1 - X0)]
                    ar = A[sy:sy + (Y1 - Y0), sx:sx + (X1 - X0)]
                    frame[Y0:Y1, X0:X1] = np.clip(reg, 0, 255).astype(np.uint8)
                    frame[H + Y0:H + Y1, X0:X1] = (np.clip(ar, 0, 1) * 255 + 0.5).astype(np.uint8)[..., None]
                pr.stdin.write(frame.tobytes())
            pr.stdin.close()
            err = pr.stderr.read().decode("utf-8", "replace")
            if pr.wait() != 0:
                raise RuntimeError(err[-300:])
            os.replace(str(out) + ".tmp.mp4", out)
        except Exception as e:
            try:
                pr.kill()
            except Exception:
                pass
            self.log(f"author image could not be made: {e}")
            return None
        return str(out)

    # ---- Napoleon Hill format: spectrum + captions on the finished picture (23 Nov 2026)
    def _hill_prepare(self, project: Project, video: str, dur: float) -> None:
        """before a finished video renders: its spectrum (from its own voice) and its captions (its .srt)"""
        self._hill_spec = None
        self._hill_caps = None
        rs = project.render
        if not (getattr(rs, "hill_spectrum", False) or (getattr(rs, "hill_captions", "") or "").strip()):
            return
        import hill_layer
        H = int(rs.height or 1080)
        hdir = self.app_dir / "cache" / "hill"
        hdir.mkdir(parents=True, exist_ok=True)
        if getattr(rs, "hill_spectrum", False):
            try:
                st = os.stat(video)
                key = zlib.crc32(json.dumps([os.path.abspath(video), st.st_size, int(st.st_mtime), round(dur, 2),
                                             H, int(rs.fps), "s2"]).encode())
                sp = str(hdir / f"spec_{key:08x}.mp4")
                t0 = time.time()
                bw, bh, x, y = hill_layer.make_spectrum(self.ffmpeg, video, sp, dur, int(rs.fps), H)
                self._hill_spec = (sp, bw, bh, x, y)
                self.recipe["spectrum"] = "on"
                self.log(f"audio spectrum ready ({time.time() - t0:.0f}s)")
            except Exception as e:
                self.log(f"audio spectrum could not be made: {e}")
        folder = (getattr(rs, "hill_captions", "") or "").strip()
        if folder:
            srt = hill_layer.find_srt(folder, video)
            if srt:
                try:
                    self._hill_caps = hill_layer.Captions(srt, int(rs.width or 1920), H)
                    self.recipe["captions"] = os.path.basename(srt)
                    self.log(f"captions: {os.path.basename(srt)} ({len(self._hill_caps.items)} lines, first at 0:00)")
                except Exception as e:
                    self.log(f"captions could not be read ({os.path.basename(srt)}): {e}")
            else:
                self.recipe["captions"] = "none"
                self.log(f"captions: no .srt for {os.path.basename(video)} in the captions folder - video made without captions")

    def _hill_layers(self, args: list, filters: list, cur: str, idx: int, F: int, adur: float, off: float):
        afx = getattr(self, "_au_fx", None)
        if afx:                                   # layer 4: one light effect over everything, the author too
            filters.append(f"[{cur}]{afx}[aufx]")
            cur = "aufx"
        spec = getattr(self, "_hill_spec", None)
        if spec and os.path.exists(spec[0]):
            import hill_layer
            path, bw, bh, x, y = spec
            args += (["-ss", f"{off:.3f}"] if off > 0.001 else []) + ["-i", path]
            g = hill_layer.SPEC_GREY
            filters.append(f"color=c=0x{g:02x}{g:02x}{g:02x}:s={bw}x{bh}:r={F},format=yuv420p[hspw]")
            mask = None
            au = getattr(self, "_au_still", None)
            if au and os.path.exists(au[0]):          # 14 Dec 2026: the line starts UNDER the photo, like Filmora
                try:
                    W_, H_ = int(au[2]), int(au[3])
                    mk = zlib.crc32(json.dumps([au[0], os.path.getsize(au[0]), bw, bh, x, y, W_, H_, round(au[1], 3)]).encode())
                    mdir = self.app_dir / "cache" / "hill"
                    mdir.mkdir(parents=True, exist_ok=True)
                    mask = hill_layer.author_mask(self.ffmpeg, au[0], W_, H_, (bw, bh, x, y), au[1],
                                                  str(mdir / f"specmask_{mk:08x}.png"))
                except Exception as e:
                    self.log(f"spectrum under the photo: could not cut it ({e}) - drawn over the photo")
                    mask = None
            filters.append(f"[{idx}:v]fps={F},format=gray[hspm0]")
            if mask:
                args += ["-loop", "1", "-framerate", str(F), "-i", mask]
                filters.append(f"[{idx + 1}:v]format=gray[hspk]")
                filters.append("[hspm0][hspk]blend=all_mode=multiply:shortest=1[hspm]")
            else:
                filters.append("[hspm0]null[hspm]")
            filters.append("[hspw][hspm]alphamerge[hspa]")
            filters.append(f"[{cur}][hspa]overlay=x={x}:y={y}:eof_action=pass:format=auto,format=yuv420p[hspv]")
            cur = "hspv"
            idx += 2 if mask else 1
        caps = getattr(self, "_hill_caps", None)
        if caps is not None:
            hdir = self.app_dir / "cache" / "hill"
            hdir.mkdir(parents=True, exist_ok=True)
            ass = str(hdir / f"caps_{os.getpid()}_{threading.get_ident()}_{int(off * 1000)}.ass")
            caps.write_part(ass, off, adur)
            fd = getattr(caps, "fontsdir", "") or ""
            if fd and os.path.isdir(fd):        # Caption Maker's own fonts (the style's font may not be installed)
                filters.append(f"[{cur}]ass='{_ff_escape_path(ass)}':fontsdir='{_ff_escape_path(fd)}'[hcap]")
            else:
                filters.append(f"[{cur}]ass='{_ff_escape_path(ass)}'[hcap]")
            cur = "hcap"
        at = getattr(self, "_au_text", None)
        if at is not None:
            hdir = self.app_dir / "cache" / "hill"
            hdir.mkdir(parents=True, exist_ok=True)
            ass = str(hdir / f"autx_{os.getpid()}_{threading.get_ident()}_{int(off * 1000)}.ass")
            at.write_part(ass, off, adur)
            filters.append(f"[{cur}]ass='{_ff_escape_path(ass)}'[autx]")
            cur = "autx"
        return cur, idx

    # ---- author format (10 Dec 2026): OSHO BODH / JUNG MIND
    AU_FX = {
        "grain": "noise=alls=7:allf=t+u",
        "grain_flicker": "noise=alls=6:allf=t+u,eq=brightness='0.010*sin(2*PI*t*7.1)+0.006*sin(2*PI*t*13.3)':eval=frame",
        "soft": "noise=alls=5:allf=t+u,vignette=angle=0.42",
        "warm_dust": "noise=alls=8:allf=t+u,colorbalance=rh=0.015:bh=-0.015",
    }
    AU_CAP_STYLES = ("white_lower", "yellow_italic", "caps_pink")

    def _author_prepare(self, project: Project, voice: str, dur: float) -> None:
        """before a video renders: the author format's light effect, its title / captions / subscribe and waveform"""
        self._au_text, self._au_fx = None, None
        rs = project.render
        if not any(getattr(rs, k, "") for k in ("author_fx", "author_title", "author_caps", "author_wave",
                                                "author_subscribe")):
            return
        rr = random.Random((self._video_seed or 0) ^ 0xA07F)
        a = getattr(project, "author", None)
        side = (getattr(a, "side", "left") or "left") if (a is not None and a.enabled) else "center"
        fx = (getattr(rs, "author_fx", "") or "").strip()
        if fx:
            key = rr.choice(list(self.AU_FX)) if fx == "auto" else fx
            if key in self.AU_FX:
                self._au_fx = self.AU_FX[key]
                self.recipe["author_fx"] = key
        import hill_layer
        W, H = int(rs.width or 1920), int(rs.height or 1080)
        title = (getattr(rs, "author_title", "") or "").strip()
        if title == "{file}":
            title = re.sub(r"^\d+[\s._-]*", "", os.path.splitext(os.path.basename(voice))[0]).strip()
        srt = ""
        folder = (getattr(rs, "author_caps", "") or "").strip()
        if folder:
            srt = hill_layer.find_srt(folder, voice) or ""
            self.recipe["captions"] = os.path.basename(srt) if srt else "none"
            self.log(f"captions: {os.path.basename(srt)}" if srt else
                     f"captions: no .srt for {os.path.basename(voice)} - video made without captions")
        st = (getattr(rs, "author_cap_style", "") or "white_lower").strip()
        if st == "auto":
            st = rr.choice(self.AU_CAP_STYLES)
        if title or srt or getattr(rs, "author_subscribe", False):
            try:
                self._au_text = hill_layer.AuthorText(
                    W, H, side, srt, st, title, (getattr(rs, "author_title2", "") or "").strip(),
                    (getattr(rs, "author_title_color", "") or "#FFE23C"), bool(getattr(rs, "author_subscribe", False)),
                    int(self._video_seed or 0), float(dur))
                if srt:
                    self.recipe["caption_style"] = st
                if title:
                    self.recipe["title"] = title
                    self.log(f"title beside the author: {title}")
            except Exception as e:
                self.log(f"author text could not be made: {e}")
        if getattr(rs, "author_wave", False) and not getattr(self, "_hill_spec", None):
            try:
                hdir = self.app_dir / "cache" / "hill"
                hdir.mkdir(parents=True, exist_ok=True)
                st_ = os.stat(voice)
                key = zlib.crc32(json.dumps([os.path.abspath(voice), st_.st_size, int(st_.st_mtime), round(dur, 2),
                                             H, int(rs.fps), "s2"]).encode())
                sp = str(hdir / f"spec_{key:08x}.mp4")
                bw, bh, x, y = hill_layer.make_spectrum(self.ffmpeg, voice, sp, dur, int(rs.fps), H)
                cx = {"left": 0.635, "right": 0.365}.get(side, 0.5) * W         # under the captions, free side
                x = int(max(0, min(W - bw, cx - bw / 2)))
                self._hill_spec = (sp, bw, bh, x, y)
                self.recipe["waveform"] = "on"
            except Exception as e:
                self.log(f"waveform could not be made: {e}")

    def _author_ref(self) -> Optional[tuple]:
        """average colour of this video's first footage picture (the photo takes on a little of it)"""
        sg = getattr(self, "_seg0", None)
        if not sg or not sg[0] or not os.path.exists(sg[0]):
            return None
        try:
            import numpy as np
            if Path(sg[0]).suffix.lower() in IMAGE_EXT:
                from PIL import Image
                a = np.asarray(Image.open(sg[0]).convert("RGB").resize((64, 36))).astype(float)
            else:
                t = float(sg[1] or 0) + 2.0
                r = subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", sg[0],
                                    "-frames:v", "1", "-vf", "scale=64:36", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                   capture_output=True, timeout=60, **_nowin())
                if len(r.stdout) < 64 * 36 * 3:
                    return None
                a = np.frombuffer(r.stdout[:64 * 36 * 3], np.uint8).reshape(36, 64, 3).astype(float)
            m = a.reshape(-1, 3).mean(0)
            return tuple(round(float(v), 1) for v in m)
        except Exception:
            return None

    def _mono_step(self, filters: list, cur: str, footage_only: bool = False) -> str:
        """black & white with a soft tone of its own per video (neutral / warm / sepia / cool / selenium)"""
        tr = random.Random(self._ls() ^ 0xB3A7)
        if footage_only:                     # Hill: grey like his Filmora B&W Style - neutral, or only a hint of tone
            tn, du, dv = tr.choices([("neutral", 0, 0), ("neutral warm hint", 0, 1), ("neutral cool hint", 1, 0)],
                                    weights=[60, 20, 20])[0]
        else:
            tn, du, dv = tr.choices([("neutral", 0, 0), ("warm", -2, 3), ("sepia", -5, 7), ("cool", 3, -2), ("selenium", 2, 2)],
                                    weights=[40, 20, 18, 12, 10])[0]
        filters.append(f"[{cur}]lutyuv=u={128 + du}:v={128 + dv}[vmono]")
        self._gs("mono", len(filters) - 1, len(filters), u=128 + du, v=128 + dv)
        self.recipe["bw"] = tn
        self.log(f"black & white: {'footage only (author + effects keep their look)' if footage_only else 'whole picture grey'}, {tn} tone")
        return "vmono"

    @staticmethod
    def _author_frame_tf(a, png: str):
        """(scale, x, y, size) for a full-canvas photo: positions.json next to the photo / in the author folder
        ({"Hellu baby 3 (9).png": [116.36, 0.5074, 0.5397]}) wins over the channel's frame_scale / x / y"""
        tf = [float(getattr(a, "frame_scale", 100.0) or 100.0), float(getattr(a, "frame_x", 0.5)),
              float(getattr(a, "frame_y", 0.5))]
        found = False
        own_size = None
        for d in dict.fromkeys([os.path.dirname(png), a.folder]):
            pj = os.path.join(d or "", "positions.json")
            try:
                if os.path.exists(pj):
                    got = json.load(open(pj, encoding="utf-8")).get(os.path.basename(png))
                    if got and len(got) >= 3:
                        tf = [float(got[0]), float(got[1]), float(got[2])]
                        if len(got) >= 4:            # set by hand in Photo setup: exact place, no extra shrink
                            own_size = float(got[3])
                        found = True
                        break
            except Exception:
                pass
        if not found and getattr(a, "auto_fit", True):        # no Filmora numbers -> place it like he does
            try:
                import hill_layer
                auto = hill_layer.auto_frame_tf(png)
                if auto:
                    tf = list(auto)
            except Exception:
                pass
        size = own_size if own_size is not None else float(getattr(a, "frame_size", 1.0) or 1.0)
        return (tf[0], tf[1], tf[2], max(0.3, min(1.5, size)))

    def _author_layers(self, project: Project, args: list[str], filters: list[str], cur: str, idx: int) -> tuple[str, int]:
        """author photo over the coloured picture, under every effect"""
        if getattr(self, "_author_done", False) or not self._author_on(project):
            return cur, idx
        self._author_done = True
        a = project.author
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        png = self._author_pick(project)
        layers = []
        if png and getattr(a, "match", False) and getattr(self, "_au_ref", None) is None:
            self._au_ref = self._author_ref()
        if png:
            clip = self._author_clip(project, png)
            if clip:
                layers.append(("au", clip, max(0.0, min(1.0, float(a.opacity))), True))
                if not (a.zoom and not self._preview_still):
                    self._au_still = (clip, max(0.0, min(1.0, float(a.opacity))), int(W), int(H))
                self.recipe["author"] = Path(png).name
                self.log(f"author image: {Path(png).name}")
        else:
            self.log("author image: no photo in the folder")
        off = float(getattr(self, "_effect_offset", 0.0) or 0.0)
        for tag, src, op, loop in layers:
            pre = ""
            if loop:
                pre = self._loop_in(args, src, off)
            else:
                path, ss = src
                args += (["-ss", f"{ss:.3f}"] if ss > 0 else []) + ["-i", path]
            filters.append(f"[{idx}:v]{pre}fps={F},split[{tag}c][{tag}m]")
            filters.append(f"[{tag}c]crop=iw:ih/2:0:0,scale={W}:{H},format=gbrp[{tag}cc]")
            filters.append(f"[{tag}m]crop=iw:ih/2:0:ih/2,scale={W}:{H},format=gray[{tag}mm]")
            filters.append(f"[{tag}cc][{tag}mm]alphamerge,format=rgba{_aa(op)}[{tag}o]")
            ea = "shortest=1" if loop else "eof_action=pass"
            filters.append(f"[{cur}][{tag}o]overlay=0:0:{ea}:format=auto,format=yuv420p[{tag}v]")
            self._gs("fx_alpha", len(filters) - 5, len(filters), input=idx, src="stack", chain=f"[{idx}:v]{pre}fps={F}", amul=op)
            cur = f"{tag}v"
            idx += 1
        return cur, idx

    def recipe_thumb(self, rid: str, src: str, t: float, out: str, w: int = 384) -> str:
        """One still: a footage frame with the recipe on it (for the Colour tab)."""
        d = self._recipes()
        r = next((x for x in d.get("recipes", []) if x["id"] == rid), None)
        if not r:
            raise RuntimeError("no such recipe")
        h = int(w * 9 / 16) // 2 * 2
        pr = Project()
        pr.render = RenderSettings(width=w, height=h, fps=25)
        args = ["-ss", f"{max(0.0, t):.2f}", "-i", src]
        filters = [f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=yuv420p[v0]"]
        old = getattr(self, "_lib_pick", {})
        self._author_defer = False
        self._lib_pick = {("recipe", self._ls()): rid}
        rec = self.recipe
        self.recipe = {}
        try:
            cur, _ = self._filmora_recipe(pr, args, filters, "v0", 1)
        finally:
            self._lib_pick = old
            self.recipe = rec
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"] + args + [
            "-filter_complex", ";".join(filters), "-map", f"[{cur}]", "-frames:v", "1", "-q:v", "3", out]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, **_nowin())
        if p.returncode != 0 or not os.path.exists(out):
            raise RuntimeError(p.stderr.strip()[-300:])
        return out

    def effect_pool(self, project: Project) -> list[str]:
        """Effects this channel may still use (styles / bans / never-used rule) - for drawing them ahead of time."""
        import fxlib
        styles = [x for x in (project.lib_effect_styles or []) if x in fxlib.STYLES] or list(fxlib.STYLES)
        ban = set(project.lib_fx_ban)
        used = set(self._lib_history().get("effects", []))
        gban = self._global_fx_ban()
        pool = [e["id"] for e in fxlib.effects() if e["style"] in styles and e["id"] not in ban and e["id"] not in used and e["id"] not in gban]
        if not self._bw(project):
            pool = [x for x in pool if not self._oldfilm(x)]
        favs = [x for x in project.lib_fx_fav if x not in ban and x not in used and x not in gban]
        return favs if (project.lib_fx_fav_only and favs) else pool

    def _library_effects(self, project: Project) -> list[EffectLayer]:
        """A matching pair (or one) from the effect library, not used recently; rendered once and cached."""
        self._step("effects")
        try:
            import fxlib
        except Exception as e:
            self.log(f"effect library not available: {e}")
            return []
        styles = [x for x in (project.lib_effect_styles or []) if x in fxlib.STYLES] or list(fxlib.STYLES)
        ban = set(project.lib_fx_ban)
        pool = [e["id"] for e in fxlib.effects() if e["style"] in styles and e["id"] not in ban
                and (project.lib_effect_rich or "|rich" not in e["id"])]    # natural by default: light / medium only
        if getattr(project, "lib_mix_own", True):
            # effect clips exported from Filmora / CapCut (shared by every channel) - same never-repeat rule
            for sp, _nm in shared_effect_clips(self.app_dir):
                oid = "own:" + sp
                if oid not in ban:
                    pool.append(oid)
            # every Filmora recipe overlay (P1-P4 sets) joins too - with any colour, same never-repeat rule (22 Oct 2026)
            for sp in recipe_effect_clips(self.app_dir):
                oid = "own:" + sp
                if oid not in ban and oid not in pool:
                    pool.append(oid)
            # your own effect clips (exported from Filmora / CapCut on black) join the library: same never-repeat rule
            for e_ in project.effects:
                if e_.enabled and e_.path and os.path.exists(e_.path) and Path(e_.path).suffix.lower() in VIDEO_EXT:
                    oid = "own:" + os.path.abspath(e_.path)
                    if oid not in ban:
                        pool.append(oid)
        gban = self._global_fx_ban()
        if gban:                                  # 🗑 deleted from the library (every channel)
            pool = [x for x in pool if x not in gban]
        favs = [x for x in project.lib_fx_fav if x not in ban and x not in gban]
        if project.lib_fx_fav_only and favs:
            pool = favs
        if not self._bw(project):
            keep_ = set(project.lib_fx_fav or []) | set(getattr(project, "lib_fx_lock", None) or [])
            n0 = len(pool)
            pool = [x for x in pool if x in keep_ or not self._oldfilm(x)]
            if n0 != len(pool) and not getattr(self, "_oldfilm_said", False):
                self._oldfilm_said = True
                self.log(f"colour channel: {n0 - len(pool)} old-film effects (grain, dirt, scratches - Napoleon Hill style) left out - they are for B&W channels only")
        if self._bw(project):                     # B&W: film grain / dust / scratches / light - no petals or hearts
            ok_st = {"Dust", "Film Scratches", "Film Dust", "Film Burn", "Projector Flicker", "Light Leak", "Light Rays",
                     "Soft Haze", "Low Fog", "Bokeh", "Snow", "Light Rain", "Sparkles", "Stars", "Shooting Stars",
                     "Spirit Orbs", "Fireflies", "Light Streaks", "Feathers"}
            ok_w = re.compile(r"grain|dust|scratch|film|noise|flicker|leak|bokeh|snow|rain|vintage|retro|old|silent|movie|"
                              r"light|sparkle|glitter|star|halo|weather|haze|fog|smoke|noir|damage|grunge|particle", re.I)
            bad_w = re.compile(r"petal|sakura|rose|heart|leaf|leaves|christmas|blossom|love|wedding|fire|lily|butterfl|pink", re.I)
            pool = [x for x in pool if (x.startswith("own:") and ok_w.search(Path(x[4:]).stem) and not bad_w.search(Path(x[4:]).stem))
                    or (not x.startswith("own:") and x.split("|")[0] in ok_st)]
        ff = [x for x in (getattr(self, "force_fx", None) or [])[:3] if not x.startswith("own:") or os.path.exists(x[4:])]
        if ff:                                    # "use this effect" on this video (Arjun, 5 Nov 2026) - wins over the lock
            self._lib_pick[("fx", self._video_seed)] = list(ff)
            self.log(f"effects picked by hand for this video: {', '.join(self.fx_name(x) for x in ff)}")
            return self._fx_layers(project, fxlib, list(ff))
        lock = self._fx_lock(project, fxlib)
        if lock:                                  # 🔒 channel effect lock: exactly these effects in every video (4 Nov 2026)
            self._lib_pick[("fx", self._video_seed)] = list(lock)
            self.log(f"effects locked for this channel: {', '.join(x if not x.startswith('own:') else Path(x[4:]).stem for x in lock)} (same in every video)")
            return self._fx_layers(project, fxlib, list(lock))
        if not pool:
            return []
        rs = project.render
        chapters = getattr(self, "_chapter_seed", None) is not None
        if chapters:
            vpool = self._lib_pick.get(("fx", self._video_seed))
            if vpool is None:
                # once per video: a set of different effects; every chapter shows a new pair from it
                cs, self._chapter_seed = self._chapter_seed, None
                pc, project.lib_effect_count = project.lib_effect_count, 1
                try:
                    vpool = []
                    for j in range(6):
                        self._lib_pick.pop(("fx", self._video_seed), None)
                        one = self._pick_fx_ids(project, pool, ban, salt=j, exclude=set(vpool))
                        if one:
                            vpool += one
                finally:
                    self._chapter_seed, project.lib_effect_count = cs, pc
                self._lib_pick[("fx", self._video_seed)] = vpool
                self.log(f"effects for this video: {len(vpool)} different, a new pair every chapter")
            need = max(1, min(3, project.lib_effect_count))
            crng = random.Random(self._ls() ^ 0xC4A9)
            last = set(getattr(self, "_prev_fx", []) or [])
            cand = [x for x in vpool if x not in last] or list(vpool)
            chosen = []
            if cand:
                chosen = [crng.choice(cand)]
                for _ in range(need - 1):
                    mates = [x for x in vpool if x not in chosen and self._fx_go(fxlib, chosen, x)]
                    mates = [x for x in mates if x not in last] or mates
                    if mates:
                        chosen.append(crng.choice(mates))
            self._prev_fx = chosen
            return self._fx_layers(project, fxlib, chosen)
        chosen = self._pick_fx_ids(project, pool, ban)
        return self._fx_layers(project, fxlib, chosen)

    def fx_name(self, fid: str) -> str:
        """a readable name for an effect id (library effect or own:<clip>)"""
        if str(fid).startswith("own:"):
            pth = Path(fid[4:])
            src = source_of(str(pth), self.app_dir) if pth.exists() else "Own"
            return f"{src} clip: " + re.sub(r"[_]+", " ", pth.stem).strip()
        try:
            import fxlib
            nm = getattr(self, "_fxnames", None)
            if nm is None:
                nm = self._fxnames = {e["id"]: e["name"] for e in fxlib.effects()}
            return "Built-in: " + nm.get(fid, fid.replace("|", " · "))
        except Exception:
            return str(fid)

    def _global_fx_ban(self) -> set:
        """effects deleted from the library (Library -> 🗑): never used on any channel again (data\fx_deleted.json)"""
        p = self.app_dir / "data" / "fx_deleted.json"
        try:
            mt = p.stat().st_mtime
        except OSError:
            return set()
        c = getattr(self, "_gban_cache", None)
        if c and c[0] == mt:
            return c[1]
        try:
            v = set(json.loads(p.read_text(encoding="utf-8")).get("ids", []))
        except Exception:
            v = set()
        self._gban_cache = (mt, v)
        return v

    @staticmethod
    def _fx_lock(project: Project, fxlib) -> list:
        """the channel's locked effects that still exist (library ids or own:<clip path>)"""
        ban = set(project.lib_fx_ban or [])
        ids = None
        out = []
        for x in (getattr(project, "lib_fx_lock", None) or [])[:3]:
            if x in ban:
                continue
            if x.startswith("own:"):
                if os.path.exists(x[4:]):
                    out.append(x)
                continue
            if ids is None:
                ids = {e["id"] for e in fxlib.effects()}
            if x in ids:
                out.append(x)
        return out

    @staticmethod
    def _fx_go(fxlib, chosen, x) -> bool:
        def _gw(a_, b_):
            if a_.startswith("own:") or b_.startswith("own:"):
                return not (a_.startswith("own:") and b_.startswith("own:")) and a_ != b_
            return fxlib.goes_with(a_, b_)
        return all(_gw(c_, x) for c_ in chosen)

    def _pick_fx_ids(self, project: Project, pool: list, ban: set, salt: int = 0, exclude: set = frozenset()) -> list:
        import fxlib
        rs = project.render
        weak = self._fx_weak()
        pool = [x for x in pool if x not in exclude and x not in weak] or [x for x in pool if x not in exclude]
        if not pool:
            return []
        rng = random.Random(((self._video_seed or 0) ^ 0xFE11) + 7919 * salt)
        key = ("fx", self._video_seed)
        chosen = self._lib_pick.get(key)
        if chosen is None:
            used = set(self._lib_history().get("effects", []))
            fresh = [x for x in pool if x not in used]
            need = max(1, min(3, project.lib_effect_count))
            if len(fresh) < need:
                # every effect used once on this channel -> a NEW ROUND starts (22 Oct 2026: rotate, never stop).
                # The last 300 used stay out, so the start of the new round is not the end of the old one.
                keep_ = min(300, len(pool) // 3)
                hist = list(self._lib_history().get("effects", []))
                recent = set(hist[-keep_:]) if keep_ else set()
                fresh = [x for x in pool if x not in recent and x not in exclude] or [x for x in pool if x not in exclude] or pool
                if self._remember_lib:
                    self._new_round = set(getattr(self, "_new_round", set())) | {"effects"}
                    self._round_keep = {**getattr(self, "_round_keep", {}), "effects": keep_}
                    self.log(f"all {len(pool)} effects used once on '{self.channel}' -> new round starts")
            fresh = self._pair_filter(fresh, "fx", need)      # same colour on another channel -> other effects
            if getattr(project, "lib_fx_match", True):
                tint = self._footage_tint()
                avoid = {"green": {"Emerald", "Mint"}, "blue": {"Sky", "Lavender"}, "warm": {"Amber", "Warm Gold"}}.get(tint, set())
                if avoid:
                    keep = [x for x in fresh if (x.split("|") + [""])[1] not in avoid]
                    if len(keep) >= need:
                        fresh = keep                 # leaves on green footage etc. would be invisible
                br = self._footage_brightness()
                fit = [x for x in fresh if x.startswith("own:") or fxlib.fits(x, br)]
                if len(fit) >= need:
                    fresh = fit                  # dark footage -> stars / glow, bright footage -> petals / sun flare
                    if br is not None:
                        self.log(f"footage brightness {br:.2f} -> {'night / dark' if br < 0.28 else 'bright'} effects")
            # effects drawn ahead of time (while the app was idle) are ready -> prefer them (still random)
            if not self._preview_still:
                fdir = str(self.app_dir / "cache" / "fx")
                ready = [x for x in fresh if x.startswith("own:") or fxlib.is_ready(x, fdir, rs.width, rs.height, rs.fps)]
                # (two of your own clips never go together -> enough library ones must stay for the other places)
                if len(ready) >= need and sum(1 for x in ready if not x.startswith("own:")) >= need - 1 and rng.random() < 0.9:
                    fresh = ready
            _, o_styles = self._others_on_footage()
            low = min((o_styles.get(x.split("|")[0], 0) for x in fresh), default=0)
            diff = [x for x in fresh if o_styles.get(x.split("|")[0], 0) <= low]
            if len(diff) >= need:
                fresh = diff                     # other effect styles than other channels used on this footage
            # pick the KIND first (sun flare, orbs, rain, your clip ...) then a design of it -> big styles with
            # many variants (petals) don't win most of the time, and every video looks really different
            if exclude:
                ek = {("own" if x.startswith("own:") else x.split("|")[0]) for x in exclude}
                other = [x for x in fresh if ("own" if x.startswith("own:") else x.split("|")[0]) not in ek]
                if other:
                    fresh = other                # a video's chapters use really different kinds
            # never the same kind as the video before (on this channel / in this run): sparkles twice in a row looked
            # like the same video (19 Oct 2026)
            kf = lambda x: x if x.startswith("own:") else x.split("|")[0]
            prev = list(self._lib_used().get(self.channel or "default", {}).get("effects", [])[-3:])
            for k_, v_ in self._lib_pick.items():
                if k_[0] == "fx" and k_ != key:
                    prev += v_ if isinstance(v_, list) else [v_]
            pk = {kf(x) for x in prev[-4:]}
            other = [x for x in fresh if kf(x) not in pk and not any(w_ in x.lower() for w_ in
                     {w for x2 in prev[-4:] for w in ("sparkle", "glitter", "dust", "bokeh", "fog", "snow", "leaves", "petal", "flare", "firefl") if w in x2.lower()})]
            if len(other) >= need:
                fresh = other
            own_fresh = [x for x in fresh if x.startswith("own:")]
            if own_fresh and sum(1 for x in fresh if not x.startswith("own:")) < need - 1:
                own_fresh = []                         # an own clip first would leave the video with fewer effects than chosen
            if own_fresh and rng.random() < 0.5:
                first = rng.choice(own_fresh)          # your Filmora / CapCut clips get a fair share
            else:
                kinds: dict[str, list[str]] = {}
                for x in fresh:
                    kinds.setdefault("own" if x.startswith("own:") else x.split("|")[0], []).append(x)
                first = rng.choice(kinds[rng.choice(sorted(kinds))])
            chosen = [first]
            for _ in range(need - 1):
                def _gw(a_, b_):
                    if a_.startswith("own:") or b_.startswith("own:"):
                        return not (a_.startswith("own:") and b_.startswith("own:")) and a_ != b_
                    return fxlib.goes_with(a_, b_)
                mates = [x for x in fresh if all(_gw(c_, x) for c_ in chosen)]
                if mates:
                    mk: dict[str, list[str]] = {}
                    for x in mates:
                        mk.setdefault("own" if x.startswith("own:") else x.split("|")[0], []).append(x)
                    chosen.append(rng.choice(mk[rng.choice(sorted(mk))]))
            for _ in range(need - len(chosen) if (self.channel or "") in self.LH_ONLY else 0):   # 20 Dec 2026 (LH 1 / LH 2 only): never fewer effects - when the
                mates = [x for x in pool if x not in chosen and x not in exclude    # short list had no partner,
                         and self._fx_go(fxlib, chosen, x)]                          # one from the channel's whole list
                if not mates:
                    break
                chosen.append(rng.choice(mates))
            for i_, x in enumerate(list(chosen)):        # your own clips: an almost empty clip shows nothing
                tries = 0
                while x.startswith("own:") and tries < 6 and self._fx_is_weak(x, x[4:]):
                    tries += 1
                    alt = [y for y in fresh if y not in chosen and y not in self._fx_weak()]
                    if not alt:
                        break
                    x = rng.choice(alt)
                    chosen[i_] = x
            self._lib_pick[key] = chosen
        return chosen

    # ---- effect visibility: a clip with only a few dim dots / one thin line shows nothing at soft opacity.
    # Measured on his clips (19 Oct): Light Rays peak ~180 (seen), Dust / Light Streaks ~100 (lost at 56 %),
    # filmora_fx_batch2_48 peak ~5 (black - empty).
    FX_PEAK_MIN = 30.0      # brightest particles (after the dim-clip lift) below this = empty -> never used
    FX_PEAK_GOOD = 85.0     # opacity x peak the eye clearly sees over bright footage (still soft)

    def _fx_weak(self) -> set:
        w = self.__dict__.get("_fx_weak_set")
        if w is None:
            try:
                w = set(json.loads((self.app_dir / "data" / "fx_weak.json").read_text(encoding="utf-8")))
            except Exception:
                w = set()
            self._fx_weak_set = w
        return w

    def _fx_vis(self, path: str) -> float:
        """how bright an effect's particles really are: the 99.9 % brightest pixel of 6 frames, after the
        dim-clip lift (0-255, cached).  A clip that is black in most frames counts as empty."""
        cache = self.__dict__.setdefault("_fx_vis_cache", {})
        if path in cache:
            return cache[path]
        v = 255.0
        try:
            L = self.duration(path) or 4.0
            g = self._fx_gain(path)
            peaks = []
            kw = _popen_kwargs()
            kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
            for f in (0.1, 0.25, 0.4, 0.55, 0.7, 0.85):
                r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{L * f:.2f}", "-i", path, "-frames:v", "1",
                                    "-vf", "scale=320:-2,format=gray", "-f", "rawvideo", "-"], timeout=30, **kw)
                b_ = sorted(r.stdout or b"")
                if b_:
                    peaks.append(max(0, b_[int(len(b_) * 0.999)] - 16) * g)
            if peaks:
                peaks.sort()
                v = min(255.0, peaks[len(peaks) // 2])          # median frame: one bright frame is not enough
        except Exception:
            v = 255.0
        cache[path] = v
        return v

    def _fx_is_weak(self, eid: str, path: str) -> bool:
        if eid in self._fx_weak():
            return True
        if self._fx_vis(path) >= self.FX_PEAK_MIN:
            return False
        self._fx_weak().add(eid)
        self.log(f"effect {Path(path).stem}: almost empty (nothing would show) - not used again")
        try:
            f = self.app_dir / "data" / "fx_weak.json"
            f.parent.mkdir(exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(self._fx_weak()), indent=1), encoding="utf-8")
            os.replace(tmp, f)
        except Exception:
            pass
        return True

    def _fx_visible(self, layer) -> None:
        """soft but SEEN: a sparse clip (few dots, one thin streak) gets more opacity, a full clip keeps it soft"""
        try:
            v = self._fx_vis(layer.path)
            if v <= 0:
                return
            need = self.FX_PEAK_GOOD / v
            if need > layer.opacity:
                new = min(1.0, need)
                lg = self.__dict__.setdefault("_fx_vis_logged", set())
                if layer.path not in lg:
                    lg.add(layer.path)
                    self.log(f"effect {Path(layer.path).stem}: sparse clip -> opacity {layer.opacity*100:.0f}% -> {new*100:.0f}% so it shows")
                layer.opacity = new
        except Exception:
            pass

    def _fx_layers(self, project: Project, fxlib, chosen: list) -> list:
        try:                                     # the effect pills: use / 🔒 / ★ / ⊘ them while the video is made (11 Nov 2026)
            have_ = {x["id"] for x in (self.recipe.get("fx_used") or []) if isinstance(x, dict)}
            self.recipe["fx_used"] = list(self.recipe.get("fx_used") or []) + \
                [{"id": x, "name": self.fx_name(x)} for x in dict.fromkeys(chosen) if x not in have_]
        except Exception:
            pass
        rs = project.render
        fxs = max(0.1, min(1.0, float(getattr(rs, "fx_strength", 0.4) or 0.4)))   # soft by default
        out = []
        folder = str(self.app_dir / "cache" / "fx")
        for eid in chosen:
            if eid.startswith("own:"):
                fp = eid[4:]
                orng = random.Random(f"{self._ls()}:{eid}")
                rfx = recipe_effect_clips(self.app_dir).get(fp)
                if rfx:
                    # Filmora set overlay: its own blend and the opacity it had in Filmora (scaled by the strength slider,
                    # default 40 % = exactly the Filmora opacity)
                    rmode = {"ovl": "stack", "add": "screen", "ovr": "ovrblend"}[rfx["kind"]]
                    rop = max(0.08, min(1.0, rfx["alpha"] * fxs / 0.4 * orng.uniform(0.9, 1.05)))
                    self.log(f"effect: Filmora set overlay {rfx['name']} ({rfx['kind']} {rop*100:.0f}%)")
                    out.append(EffectLayer(path=fp, mode=rmode, opacity=rop, name="Filmora clip: " + rfx["name"], lib=""))
                    if rmode == "screen":
                        self._fx_visible(out[-1])
                    continue
                nm_ = dict(shared_effect_clips(self.app_dir)).get(fp) or Path(fp).stem
                src_ = source_of(fp, self.app_dir)
                self.log(f"effect: {src_} clip {nm_}")
                out.append(EffectLayer(path=fp, mode="screen", opacity=fxs * orng.uniform(0.88, 1.12),
                                       name=f"{src_} clip: " + nm_, lib=""))
                self._fx_visible(out[-1])
                continue
            self.log(f"effect: {fxlib.name_of(eid)} (made once, then reused)")
            try:
                if self._preview_still:          # one picture only: a few frames are enough (fast)
                    path = fxlib.render(eid, folder, self.ffmpeg, seconds=0.5, width=rs.width, height=rs.height, fps=rs.fps,
                                        stop=self._stop.is_set, seamless=False)
                else:
                    em = EtaMeter(30.0)
                    def _fxp(f, em=em):
                        if self._remember_lib:
                            self.live = em.update(f)
                            self.progress("effects", f, fmt_time(self.live["eta"]) if self.live["eta"] else "")
                    path = fxlib.render(eid, folder, self.ffmpeg, seconds=30.0, width=rs.width, height=rs.height, fps=rs.fps,
                                        stop=self._stop.is_set, progress=_fxp)
            except Exception as e:
                self.log(f"effect {eid} failed: {e}")
                continue
            solid = eid.split("|")[0] in getattr(fxlib, "SOLID", set())
            orng = random.Random(f"{self._ls()}:{eid}")      # same for every parallel part (no jump)
            out.append(EffectLayer(path=path, mode="luma" if solid else "screen",
                                   opacity=fxs * (orng.uniform(0.95, 1.2) if solid else orng.uniform(0.88, 1.12)),
                                   name="Built-in: " + fxlib.name_of(eid), lib=eid))
            if not self._preview_still and not solid:
                if self._fx_is_weak(eid, path):
                    out.pop()                     # empty design: dropped now, never picked again
                else:
                    self._fx_visible(out[-1])
        self._prune_fx_cache(folder, keep=200)
        return out

    @staticmethod
    def _prune_fx_cache(folder: str, keep: int = 200) -> None:
        try:
            fs = sorted((os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".mp4")),
                        key=lambda p: os.path.getmtime(p), reverse=True)
            for p in fs[keep:]:
                os.remove(p)
        except Exception:
            pass

    def _bake_lut(self, lut_chain: str, tone: list[str], size_level: int = 6) -> Optional[str]:
        """One .cube = the given lut3d chain followed by the tone filters (eq / hue / colorbalance), built by running
        those exact ffmpeg filters once over an identity Hald image.  Cached in cache/looks/baked_*.cube."""
        try:
            import numpy as np
            key = lut_chain + "|" + "|".join(tone) + f"|{size_level}"
            out = self.app_dir / "cache" / "looks" / f"baked_{zlib.crc32(key.encode('utf-8')) & 0xFFFFFFFF:08x}.cube"
            if out.exists() and out.stat().st_size > 1000:
                return str(out)
            out.parent.mkdir(parents=True, exist_ok=True)
            n = size_level * size_level                      # cube size (level 6 -> 36)
            side = size_level ** 3                           # hald image side (216)
            chain = lut_chain.replace(":interp=nearest", ":interp=trilinear")
            vf = f"format=gbrp,{chain},format=yuv444p,{','.join(tone)},format=rgb48le"
            kw = _popen_kwargs()
            kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
            r = subprocess.run([self.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"haldclutsrc={size_level}", "-frames:v", "1",
                                "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb48le", "-"], timeout=60, **kw)
            a = np.frombuffer(r.stdout or b"", dtype="<u2")
            if a.size != side * side * 3:
                return None
            a = (a.reshape(-1, 3).astype(np.float64) / 65535.0)
            lines = [f"TITLE \"baked\"", f"LUT_3D_SIZE {n}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
            lines += [f"{x:.6f} {y:.6f} {z:.6f}" for x, y, z in a]      # hald order = .cube order (red fastest)
            tmp = out.with_suffix(".tmp")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.replace(tmp, out)
            return str(out)
        except Exception as e:
            self.log(f"baked look skipped: {e}")
            return None

    # ---- GPU render (gpugraph.py): the CPU chain's steps are recorded, then swapped for one OpenCL pass
    _gpu_dev: Optional[str] = None
    _gpu_tested = False

    def _gs(self, op: str, i0: int, i1: int, **kw) -> None:
        """record one step of the chain (filters[i0:i1] are its CPU filters)"""
        if self._gspec is not None:
            self._gspec.append({"op": op, "f": list(range(i0, i1)), **kw})

    def gpu_device(self) -> Optional[str]:
        """the OpenCL device that passed the self-test (once per app run), or None"""
        if not Engine._gpu_tested:
            Engine._gpu_tested = True
            try:
                import gpugraph
                dev, note = gpugraph.self_test(self.ffmpeg, self.app_dir / "cache" / "gpu")
                Engine._gpu_dev = dev
                self.gpu_note = note
                self.log("GPU render: " + ("ON (" + dev.split(",", 1)[-1] + ")" if dev else "not available - " + note[:200]))
            except Exception as e:
                Engine._gpu_dev = None
                self.gpu_note = str(e)
                self.log(f"GPU render: not available ({e})")
        return Engine._gpu_dev

    def _gpu_swap(self, project: Project, args: list, filters: list, g0: int, c0: str, cur: str, idx: int,
                  W: int, H: int, F: int, dev: str, length: float = 0.0) -> tuple[str, int]:
        """every filter from g0 on is a known step -> replaced by hwupload + one OpenCL kernel + hwdownload"""
        spec = self._gspec or []
        need = set(range(g0, len(filters)))
        have = set(i for st in spec for i in st["f"])
        if not spec or need != have:
            miss = sorted(need - have)
            what = [re.sub(r"\[[^\]]*\]", "", filters[i])[:40] for i in miss[:3]]
            self.log("GPU render: this look has a step the GPU part does not do yet -> CPU (" + "; ".join(what) + ")")
            self.recipe["render"] = "CPU"
            return cur, idx
        try:
            import gpugraph
            gdir = self.app_dir / "cache" / "gpu"
            tb = f"settb=1/{F},setpts=N"
            out: list[str] = []
            roles = gpugraph.plan_roles(spec)
            planes: dict = {}                  # plane name -> label of its hw frames (split 3 ways: [lab0][lab1][lab2])

            def up(src_label, name):
                out.append(f"[{src_label}]hwupload,split=3[{name}0][{name}1][{name}2]")
                planes[name] = name

            def yuv_planes(chain_head, name, alpha=False):
                ext = "y+u+v+a" if alpha else "y+u+v"
                labs = [f"{name}_y", f"{name}_u", f"{name}_v"] + ([f"{name}_a"] if alpha else [])
                out.append(f"{chain_head},format={'yuva420p' if alpha else 'yuv420p'},{tb},extractplanes={ext}"
                           + "".join(f"[e{l}]" for l in labs))
                for l in labs:
                    up(f"e{l}", l)

            glow = next((st for st in spec if st["op"] == "glow"), None)
            if glow:
                out.append(f"[{c0}]{tb},split[gma][ggb]")
                out.append("[gma]format=yuv420p,extractplanes=y+u+v[emY][emU][emV]")
                out.append(f"[ggb]scale={glow['w4']}:{glow['h4']}:flags=fast_bilinear,format=gray,"
                           f"lut=y='clip((val-{glow['thr']})*3,0,255)',gblur=sigma={glow['sig']:.1f}[eglow]")
                up("eglow", "glow")
            else:
                out.append(f"[{c0}]{tb},format=yuv420p,extractplanes=y+u+v[emY][emU][emV]")
            for p in ("mY", "mU", "mV"):
                up("e" + p, p)
            for r in roles:
                st, n, k_ = r.get("step"), r["name"], r["kind"]
                if k_ == "gray":
                    continue
                if k_ == "lut":
                    png, n_ = gpugraph.cube_to_png(self.ffmpeg, st["cube"], gdir)
                    st["n"] = n_
                    args += ["-i", png]
                    out.append(f"[{idx}:v]format=rgba64le,{tb}[e{n}]")
                    up(f"e{n}", n)
                    idx += 1
                elif k_ in ("yuv", "stack"):
                    yuv_planes(st["chain"], n)
                elif k_ == "yuva":
                    yuv_planes(st["chain"] + "null", n, alpha=True)
                elif k_ == "rgba":
                    if re.fullmatch(r"\[[^\]]*\]", st["chain"]):     # just an input label
                        head = st["chain"] + "null"
                    else:
                        head = re.sub(r"(,format=yuva420p)?\[[^\]]*\]$", "", st["chain"])
                    out.append(f"{head},format=rgba,{tb}[e{n}]")
                    up(f"e{n}", n)
            order = []
            for r in roles:
                order += gpugraph._role_planes(r)
            for i_, mode in enumerate(("y", "u", "v")):
                src = gpugraph.build_kernel(spec, W, H, F, mode)
                kp = gpugraph.write_kernel(src, gdir)
                first = {"y": ["mY", "mU", "mV"], "u": ["mU", "mY", "mV"], "v": ["mV", "mY", "mU"]}[mode]
                ins = "".join(f"[{planes[p]}{i_}]" for p in first + order)
                out.append(f"{ins}program_opencl=source='{_ff_escape_path(kp)}':kernel=avm:inputs={3 + len(order)},"
                           f"hwdownload,format=gray[go{mode}]")
            # trim: the kernel keeps going while the looping effects run -> the picture ends where the video ends
            tr = f",trim=duration={length + 0.5:.3f}" if length > 0 else ""
            out.append(f"[goy][gou][gov]mergeplanes=0x001020:yuv420p{tr}[gout]")
        except Exception as e:
            self.log(f"GPU render: could not build the GPU part ({e}) -> CPU")
            self.recipe["render"] = "CPU"
            return cur, idx
        if length > 0:
            # the looping effect clips get an end (= the video's length): the GPU pass waits for ALL its inputs,
            # an endless effect would keep it running after the footage ended
            fx_in = {int(st["input"]) for st in spec if st["op"] in ("fx_alpha", "fx_blend") and "input" in st}
            for st in spec:
                if st["op"] == "fx_blend":
                    m_ = re.match(r"^\[(\d+):v\]", st.get("chain", ""))
                    if m_:
                        fx_in.add(int(m_.group(1)))
            skip = {}            # input -> seconds cut off its start by trim (part 2..): the input must run that much longer
            for st in spec:
                m_ = re.match(r"^\[(\d+):v\]trim=start=([\d.]+)", st.get("chain", ""))
                if m_:
                    skip[int(m_.group(1))] = float(m_.group(2))
            pos, k_ = [], -1
            for i_, a_ in enumerate(args):
                if a_ == "-i":
                    k_ += 1
                    if k_ in fx_in:
                        pos.append((i_, skip.get(k_, 0.0)))
            for i_, sk_ in reversed(pos):
                args[i_:i_] = ["-t", f"{length + 0.2 + sk_:.3f}"]
        filters[g0:] = out
        args[0:0] = ["-init_hw_device", dev, "-filter_hw_device", "avmcl"]
        self.recipe["render"] = "GPU"
        return "gout", idx

    def _reframe_params(self, project: Project, W: int, H: int):
        """The reframe _simple_look will choose for this video (same random numbers) -> (cw, ch, ox, oy, flip),
        or None when the look does not reframe."""
        rs = project.render
        style = (rs.look_style or "library") if rs.look_random else "off"
        if style not in ("simple", "library", "lut", "mix"):
            return None
        lr = random.Random((self._video_seed or 0) ^ 0x5EED)
        flip = bool(rs.flip_random and lr.random() < 0.5)
        cp = max(0.0, min(3.0, float(rs.crop_random)))
        if cp <= 0:
            return None
        z = 1 + lr.uniform(0.35, 1.0) * cp / 100.0
        cw, ch = int(W / z) // 2 * 2, int(H / z) // 2 * 2
        ox, oy = lr.randint(0, W - cw), lr.randint(0, H - ch)
        return (cw, ch, ox, oy, flip)

    def _simple_look(self, rs: RenderSettings, filters: list[str], cur: str, W: int, H: int, small: bool = False) -> str:
        """Same footage, a little different every video: mirror on some, a 1-3 % reframe, and tiny brightness /
        contrast / saturation / warmth / hue changes that keep the footage looking like itself.
        No tint, no LUT, no vignette, no grain."""
        lr = random.Random((self._video_seed or 0) ^ 0x5EED)
        steps = []
        flip = bool(rs.flip_random and lr.random() < 0.5)
        if flip:
            steps.append("hflip")
        self.recipe["flip"] = flip
        cp = max(0.0, min(3.0, float(rs.crop_random)))
        if cp > 0:
            z = 1 + lr.uniform(0.35, 1.0) * cp / 100.0
            cw, ch = int(W / z) // 2 * 2, int(H / z) // 2 * 2
            ox, oy = lr.randint(0, W - cw), lr.randint(0, H - ch)
            pre_ = getattr(self, "_reframe_in", None)
            if pre_ and tuple(pre_[:4]) == (cw, ch, ox, oy):
                self._reframe_in = None               # already done in the first scale (render_unique)
            else:
                steps.append(f"crop={cw}:{ch}:{ox}:{oy},scale={W}:{H}:flags=lanczos")
        k = 0.5 if small else 1.0                 # library look already changes the colour -> keep this half
        bri = lr.uniform(-0.015, 0.015) * k
        con = 1 + lr.uniform(-0.03, 0.03) * k
        sat = 1 + lr.uniform(-0.05, 0.05) * k
        gam = 1 + lr.uniform(-0.03, 0.03) * k
        hue = lr.uniform(-2.0, 2.0) * k
        warm = lr.uniform(-0.02, 0.02) * k        # + warmer, - cooler (midtones only)
        tone = [f"eq=brightness={bri:.4f}:contrast={con:.4f}:saturation={sat:.4f}:gamma={gam:.4f}",
                f"hue=h={hue:.2f}", f"colorbalance=rm={warm:.4f}:bm={-warm:.4f}"]
        baked = False
        m_ = re.match(r"^\[([^\]]+)\](lut3d=.*),format=yuv420p\[" + re.escape(cur) + r"\]$", filters[-1]) if filters else None
        if m_:
            # speed: the library colour LUT(s) + these small tone changes become ONE lut (made once, cached) -
            # same picture, the eq / hue / colorbalance passes over every frame are gone
            ip = "nearest" if ":interp=nearest" in m_.group(2) else "trilinear"
            cube = self._bake_lut(m_.group(2), tone)
            if cube:
                filters[-1] = (f"[{m_.group(1)}]" + (",".join(steps) + "," if steps else "") +
                               f"lut3d=file='{_ff_escape_path(cube)}':interp={ip},format=yuv420p[vr]")
                baked = True
                if self._gspec is not None and all(x_ == "hflip" for x_ in steps):
                    if steps:
                        self._gs("hflip", 0, 0)
                    self._gs("lut", len(filters) - 1, len(filters), cube=cube)
        if not baked:
            steps0 = list(steps)
            steps += tone
            filters.append(f"[{cur}]{','.join(steps)},format=yuv420p[vr]")
            if self._gspec is not None and all(x_ == "hflip" for x_ in steps0):
                cube_ = self._bake_lut("null", tone)          # GPU: the small tone changes as one LUT
                if cube_:
                    if steps0:
                        self._gs("hflip", 0, 0)
                    self._gs("lut", len(filters) - 1, len(filters), cube=cube_)
        look = (f"{'small' if small else 'simple'} · {'mirror · ' if flip else ''}bright {bri:+.3f} · contrast {con:.2f} · "
                f"sat {sat:.2f} · hue {hue:+.1f}° · {'warm' if warm >= 0 else 'cool'} {abs(warm):.3f}")
        self.recipe["look"] = look
        self.log("look: " + look)
        return "vr"

    # ---- render the loop
    def render_loop(self, project: Project, segs: list[dict], out_path: str) -> float:
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        D = float(rs.crossfade)
        enc = pick_encoder(self.ffmpeg, rs.codec, rs.encoder)
        self.log(f"encoder: {enc}")

        args: list[str] = []
        filters: list[str] = []
        n = len(segs)
        for i, s in enumerate(segs):
            if s["is_image"]:
                args += ["-loop", "1", "-framerate", str(F), "-t", f"{s['length']:.3f}", "-i", s["path"]]
            else:
                args += ["-reinit_filter", "0", "-ss", f"{s['start']:.3f}", "-t", f"{s['length']:.3f}", "-i", s["path"]]
            mf = self._motion_filter(s, rs)
            filters.append(f"[{i}:v]fps={F},{mf},format=yuv420p,setpts=PTS-STARTPTS,"
                           f"trim=duration={s['length']:.3f}[c{i}]")

        # xfade chain
        prev = "c0"
        offset = segs[0]["length"] - D
        for i in range(1, n):
            out = f"x{i}" if i < n - 1 else "chain"
            filters.append(f"[{prev}][c{i}]xfade=transition=fade:duration={D:.3f}:offset={offset:.3f}[{out}]")
            prev = out
            offset += segs[i]["length"] - D
        # cut at the end of the last crossfade -> frame == first frame of the loop
        loop_len = sum(s["length"] for s in segs[:-1]) - (n - 1) * D + D
        loop_len = round(loop_len - 1.0 / F, 3)
        cur = "chain"
        filters.append(f"[{cur}]trim=duration={loop_len:.3f},setpts=PTS-STARTPTS[v0]")
        cur = "v0"

        cur, idx = self._post_chain(project, args, filters, cur, n)

        fc = ";".join(filters)
        out_args = ["-map", f"[{cur}]", "-an", "-r", str(F)] + encoder_args(enc, rs.quality, F) + \
                   ["-map_metadata", "-1", "-movflags", "+faststart", out_path]
        args = args + ["-filter_complex", fc] + out_args
        self.log(f"rendering loop: {len(segs)-1} clips, {fmt_time(loop_len)} long")
        self._run(args, loop_len, "loop")
        real = media_duration(self.ffprobe, out_path)
        return real if real > 0 else loop_len

    # ---- final assemble
    def _footage_tint(self) -> str:
        """'green' / 'blue' / 'warm' / '' - the main colour of the footage this video starts with."""
        sg = getattr(self, "_seg0", None)
        if not sg or not sg[0] or Path(sg[0]).suffix.lower() not in VIDEO_EXT:
            return ""
        try:
            kw = _popen_kwargs()
            kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
            r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{sg[1] + 5:.2f}", "-i", sg[0], "-frames:v", "1",
                                "-vf", "scale=32:18,format=rgb24", "-f", "rawvideo", "-"], timeout=30, **kw)
            b = r.stdout or b""
            if len(b) < 3:
                return ""
            R, G, B = (sum(b[i::3]) / (len(b) / 3) for i in range(3))
            if G > R * 1.08 and G > B * 1.08:
                return "green"
            if B > R * 1.1 and B >= G:
                return "blue"
            if R > B * 1.25 and R >= G:
                return "warm"
        except Exception:
            pass
        return ""

    def _fx_gain(self, path: str) -> float:
        """How much to brighten an effect clip so its particles really show (dim library bokeh peaks ~60/255).
        Measured once per clip from a few frames: the bright part of the particles is lifted to ~170."""
        cache = self.__dict__.setdefault("_fx_gain_cache", {})
        if path in cache:
            return cache[path]
        g = 1.0
        try:
            L = self.duration(path) or 4.0
            lit = []
            for f in (0.2, 0.45, 0.7, 0.9):
                kw = _popen_kwargs()
                kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
                r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{L * f:.2f}", "-i", path, "-frames:v", "1",
                                    "-vf", "scale=320:-2,format=gray", "-f", "rawvideo", "-"], timeout=30, **kw)
                lit += [b for b in (r.stdout or b"") if b > 14]
            if len(lit) > 40:
                lit.sort()
                p95 = lit[int(len(lit) * 0.95)]
                g = max(1.0, min(2.2, 150.0 / max(1, p95)))        # a little lift only - soft, not loud
        except Exception:
            g = 1.0
        cache[path] = g
        return g

    def _footage_brightness(self) -> float | None:
        """Average brightness (0-1) of the footage this video starts with - picks fitting effects."""
        sg = getattr(self, "_seg0", None)
        if not sg or not sg[0] or Path(sg[0]).suffix.lower() not in VIDEO_EXT:
            return None
        ck = (sg[0], round(float(sg[1] or 0), 1))
        bc = getattr(self, "_br_cache", None)
        if bc and bc[0] == ck:
            return bc[1]
        v = self._footage_brightness_read(sg)
        self._br_cache = (ck, v)
        return v

    def _footage_brightness_read(self, sg) -> float | None:
        vals = []
        for dt in (2, 30, 60):
            try:
                kw = _popen_kwargs()
                kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
                r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{sg[1] + dt:.2f}", "-i", sg[0], "-frames:v", "1",
                                    "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "-"], timeout=30, **kw)
                if r.stdout:
                    vals.append(sum(r.stdout) / len(r.stdout) / 255.0)
            except Exception:
                pass
        return sum(vals) / len(vals) if vals else None

    def best_thumbnail(self, path: str, adur: float) -> None:
        """Pick the best-looking frame of the video (sharp, colourful, well lit) as '<video> thumbnail.jpg'."""
        try:
            import numpy as np
            from PIL import Image
            import io
            kw = _popen_kwargs()
            kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
            best, best_s = None, -1.0
            for i in range(12):
                t = adur * (0.05 + 0.9 * i / 11)
                png = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                                      "-vf", "scale=1280:-2", "-f", "image2pipe", "-vcodec", "png", "-"], timeout=60, **kw).stdout
                if not png:
                    continue
                im = Image.open(io.BytesIO(png)).convert("RGB")
                a = np.asarray(im.resize((320, 180)), np.float32) / 255
                g = a.mean(-1)
                sharp = float(np.abs(np.diff(g, axis=0)).mean() + np.abs(np.diff(g, axis=1)).mean())
                sat = float((a.max(-1) - a.min(-1)).mean())
                lum = float(g.mean())
                score = sharp * 4 + sat - abs(lum - 0.5) * 0.8
                if score > best_s:
                    best, best_s = im, score
            if best is not None:
                out = str(Path(path).with_suffix("")) + " thumbnail.jpg"
                if out.endswith(".mp4.part thumbnail.jpg"):
                    out = out.replace(".mp4.part thumbnail.jpg", " thumbnail.jpg")
                best.save(out, quality=92)
                self.log(f"thumbnail picture saved: {os.path.basename(out)}")
        except Exception as e:
            self.log(f"thumbnail skipped: {e}")

    def picture_breaks(self, path: str, points: list, span: float = 1.2) -> Optional[str]:
        """Decodes a little picture at each point (joins, the end).  -> 'picture breaks at 34:52' or None.
        A part that was spoiled (two writers, cut short, broken join) shows here even when the length looks right."""
        kw = _popen_kwargs()
        kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
        need = 32 * 18 * max(3, int(span * 10))           # at least ~1/3 of the frames in the window
        for t in points:
            t = max(0.0, float(t))
            try:
                r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-t", f"{span:.2f}",
                                    "-map", "0:v:0", "-vf", "scale=32:18,format=gray", "-f", "rawvideo", "-"],
                                   timeout=120, **kw)
                err = (r.stderr or b"").decode("utf-8", "replace").strip()
                if r.returncode != 0 or len(r.stdout or b"") < need or err:
                    return f"picture breaks at {fmt_time(t)}" + (f" ({err.splitlines()[0][:80]})" if err else "")
            except subprocess.TimeoutExpired:
                return f"picture stuck at {fmt_time(t)}"
            except Exception as e:
                return f"picture check at {fmt_time(t)} failed: {e}"
        return None

    def video_length(self, path: str) -> float:
        """length of the picture itself (not the file / sound)"""
        try:
            r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=duration", "-of", "default=nw=1:nk=1", path], timeout=60, **_popen_kwargs())
            return float((r.stdout or "0").strip().splitlines()[0])
        except Exception:
            return 0.0

    def part_problem(self, path: str, dur: float) -> Optional[str]:
        """a rendered part: right picture length and the picture decodes at its start, middle and end"""
        if not os.path.isfile(path):
            return "missing"
        vl = self.video_length(path)
        if abs(vl - dur) > 0.6:
            return f"picture {fmt_time(vl)} but should be {fmt_time(dur)}"
        return self.picture_breaks(path, [0.0, max(0.0, dur / 2), max(0.0, dur - 1.6)])

    def qc_points(self, dur: float, extra: int = 10) -> list:
        """where to look: every join of the parallel parts, some footage cuts, and the end (not every clip)"""
        pts = [float(x) for x in (getattr(self, "_part_joins", None) or []) if 0 < x < dur]
        try:
            joins = [float(j) for j in (self.timeline("", dur).get("joins") or []) if 1 < j < dur - 2]
        except Exception:
            joins = []
        if joins:
            step = max(1, len(joins) // extra)
            pts += joins[::step][:extra]
        pts = sorted(set(round(p_, 2) for p_ in pts))
        out = []
        for p_ in pts:                                    # a little before + after each join
            out.append(max(0.0, p_ - 0.6))
        out.append(max(0.0, dur - 2.5))                  # the end
        return out

    def verify_output(self, path: str, adur: float) -> None:
        """Automatic quality check before a video counts as done: right length, picture and sound present,
        not black, not silent.  Raises 'Quality check failed: ...' (the app then makes the video again once)."""
        if self._remember_lib:
            self.progress("qc", 0.0, "")
            self.log("checking the finished video: length, picture at the joins and the end, sound")
        problems = []
        try:
            r = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "stream=codec_type,duration:format=duration",
                                "-of", "json", path], **_popen_kwargs())
            info = json.loads(r.stdout or "{}")
            types = [s_.get("codec_type") for s_ in info.get("streams", [])]
            dur = float(info.get("format", {}).get("duration") or 0)
            if "video" not in types:
                problems.append("no picture")
            if "audio" not in types:
                problems.append("no sound")
            if abs(dur - adur) > max(1.5, adur * 0.01):
                problems.append(f"length {fmt_time(dur)} but the voice is {fmt_time(adur)}")
            vl = self.video_length(path)
            if "video" in types and vl and abs(vl - adur) > max(1.5, adur * 0.01):
                problems.append(f"picture ends at {fmt_time(vl)} but the video is {fmt_time(adur)}")
        except Exception as e:
            problems.append(f"could not read the file ({e})")
        if not problems:
            # 16 Dec 2026 (hay's mind 2 failed 5 times, 'picture breaks at 46:15'): a Video Maker file whose picture is
            # a little shorter than its voice (inside the length check above) - the end check looks at the picture's
            # own end, not past it
            try:
                pe = float(vl) if vl and 0 < vl < adur else adur
            except Exception:
                pe = adur
            br = self.picture_breaks(path, self.qc_points(pe))
            if br:
                problems.append(br)
        if not problems:
            kw = _popen_kwargs()
            kw.pop("text", None); kw.pop("encoding", None); kw.pop("errors", None)
            dark, quiet, n, grey = 0, 0, 0, 0
            for frac in (0.1, 0.35, 0.6, 0.85):
                t = max(0.0, adur * frac)
                try:
                    v = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                                        "-vf", "scale=64:36,format=rgb24", "-f", "rawvideo", "-"], timeout=60, **kw).stdout or b""
                    if v and sum(v) / len(v) < 6:
                        dark += 1
                    if len(v) >= 3:              # colour check: how far apart R, G, B are (0 = black & white)
                        px = [v[i_:i_ + 3] for i_ in range(0, len(v) - 2, 3)]
                        if sum(max(p_) - min(p_) for p_ in px) / len(px) < 5:
                            grey += 1
                    a_ = subprocess.run([self.ffmpeg, "-hide_banner", "-ss", f"{t:.2f}", "-t", "8", "-i", path, "-vn",
                                         "-af", "volumedetect", "-f", "null", "-"], timeout=60, **_popen_kwargs()).stderr or ""
                    m = re.search(r"max_volume:\s*(-?[0-9.]+|-inf)", a_)
                    if m and (m.group(1) == "-inf" or float(m.group(1)) < -60):
                        quiet += 1
                    n += 1
                except Exception:
                    pass
            if n and dark == n:
                problems.append("the picture is black")
            elif n and grey == n and not self.recipe.get("bw"):      # a black & white video is grey on purpose
                problems.append("the colour is gone (black & white picture)")
            if n and quiet == n:
                problems.append("the sound is silent")
        if problems:
            raise RuntimeError("Quality check failed: " + ", ".join(problems))
        self.log("quality check passed: length, picture (joins + end) and sound OK")

    def _match_source(self, project: Project, footage: list[str]) -> None:
        """Output size and fps = the footage's own, so the footage is never scaled (same quality as given)."""
        for f in footage:
            if Path(f).suffix.lower() not in VIDEO_EXT:
                continue
            try:
                r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=width,height,r_frame_rate", "-of", "csv=p=0", f], **_popen_kwargs())
                w, h, fr = (r.stdout or "").strip().split(",")[:3]
                a, b = (fr.split("/") + ["1"])[:2]
                fps = int(round(float(a) / max(1.0, float(b))))
                w, h = int(w) // 2 * 2, int(h) // 2 * 2
                if w >= 320 and h >= 240 and 10 <= fps <= 120:
                    rs = project.render
                    if (rs.width, rs.height, rs.fps) != (w, h, fps):
                        self.log(f"output = footage: {w}x{h} {fps} fps")
                    rs.width, rs.height, rs.fps = w, h, fps
                return
            except Exception:
                continue

    def _acodec(self, project: Project, audio_path: str, amap: str) -> list[str]:
        """Voice exactly as given: copied untouched when nothing is mixed in (AAC / MP3 / ALAC sources); otherwise
        encoded at 320k with the voice's own sample rate (the best a YouTube upload keeps)."""
        rs = project.render
        if not amap.startswith("["):
            try:
                r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                                    "stream=codec_name", "-of", "default=nw=1:nk=1", audio_path], **_popen_kwargs())
                if (r.stdout or "").strip() in ("aac", "mp3", "alac"):
                    return ["-c:a", "copy"]
            except Exception:
                pass
        sr = "48000"
        try:
            r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                                "stream=sample_rate", "-of", "default=nw=1:nk=1", audio_path], **_popen_kwargs())
            v = (r.stdout or "").strip()
            if v in ("44100", "48000"):
                sr = v
        except Exception:
            pass
        br = rs.audio_bitrate if getattr(rs, "audio_keep", True) is False else "320k"
        return ["-c:a", "aac", "-b:a", br, "-ar", sr]

    # ---- background music bed: one continuous file as long as the video
    # ---- background music order per channel:  data\music_used.json -> {"<channel>|<folder>": {"next": n, "used": [...]}}
    def _music_file(self) -> Path:
        return self.app_dir / "data" / "music_used.json"

    def _music_state(self) -> dict:
        try:
            return json.loads(self._music_file().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _music_key(self, mu: "MusicSettings") -> str:
        return f"{self.channel or 'default'}|{os.path.normcase(str(mu.folder or '').strip())}"

    def music_next(self, mu: "MusicSettings", tracks: list[str]) -> str:
        """The track the next video of this channel starts with (in-order mode) - for the app."""
        tracks = sorted(tracks, key=natural_key)
        if not tracks:
            return ""
        st = self._music_state().get(self._music_key(mu), {})
        return os.path.basename(tracks[int(st.get("next", 0)) % len(tracks)])

    def _music_first(self, mu: "MusicSettings", tracks: list[str], rng: random.Random) -> list[str]:
        """Track order for this video.  in_order: bg1, bg2 ... each video starts with the channel's next track.
        random: a track this channel did not use yet (every track once before any repeats).  Saved only when the
        video is finished; tracks of videos still rendering are held, so two videos at once never share a start."""
        tracks = sorted(tracks, key=natural_key)
        names = [os.path.basename(t) for t in tracks]
        key = self._music_key(mu)
        keep = bool(getattr(self, "_remember_lib", False))
        with _MUSIC_LOCK:
            st = self._music_state().get(key, {})
            held = _MUSIC_HELD.setdefault(key, set())
            if getattr(mu, "order", "random") == "in_order":
                n = int(st.get("next", 0))
                while n in held and n < int(st.get("next", 0)) + len(tracks):
                    n += 1
                i = n % len(tracks)
                if keep:
                    held.add(n)
                    self._music_hold = (key, n, "next", len(tracks))
                return tracks[i:] + tracks[:i]
            used = set(st.get("used", [])) | {h for h in held if isinstance(h, str)}
            fresh = [t for t, nm in zip(tracks, names) if nm not in used]
            if not fresh:
                fresh = [t for t, nm in zip(tracks, names) if nm not in held] or tracks
            if len(fresh) > 1:                    # never the same track as the last video
                fresh = [t for t in fresh if os.path.basename(t) != st.get("last")] or fresh
            first = rng.choice(fresh)
            if keep:
                held.add(os.path.basename(first))
                self._music_hold = (key, os.path.basename(first), "used", len(tracks))
            rest = [t for t in tracks if t != first]
            rng.shuffle(rest)
            if int(getattr(mu, "tracks_per_video", 0) or 0) > 1:    # N tracks per video: the not-used-yet ones first
                rest.sort(key=lambda t: os.path.basename(t) in used or os.path.basename(t) in held)
            return [first] + rest

    def _music_commit(self) -> None:
        h = getattr(self, "_music_hold", None)
        if not h:
            return
        key, v, kind, total = h
        try:
            with _MUSIC_LOCK:
                allm = self._music_state()
                st = allm.setdefault(key, {"next": 0, "used": []})
                if kind == "next":                                     # N tracks per video: the next video starts N on
                    st["next"] = max(int(st.get("next", 0)), int(v) + max(1, len(getattr(self, "_music_extra", None) or [])))
                else:
                    names = [v] + [x for x in (getattr(self, "_music_extra", None) or []) if x != v]
                    u = [x for x in st.get("used", []) if x not in names] + names
                    if len(set(u)) >= total:                           # every track used once -> new round
                        u = names if (len(names) > 1 and len(names) < total) else []   # (this video's tracks wait a round)
                    st["used"] = u
                    st["last"] = v
                p = self._music_file()
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(allm, indent=1), encoding="utf-8")
                os.replace(tmp, p)
        except Exception as e:
            self.log(f"music order not saved: {e}")

    def _music_release(self) -> None:
        h = getattr(self, "_music_hold", None)
        self._music_hold = None
        if h:
            with _MUSIC_LOCK:
                _MUSIC_HELD.get(h[0], set()).discard(h[1])

    def music_cache_clean(self, keep: Optional[set] = None, max_bytes: float = 3e9) -> int:
        """Arjun (20 Oct 2026, the music cache had grown to 24 GB): a video's music bed is deleted when the video is
        done; beds left by a closed / crashed app go after 3 h; prepared track copies are kept newest-used first up to
        3 GB (and none unused for 14 days). Only files in cache/music - the music folders are never touched."""
        cdir = self.app_dir / "cache" / "music"
        if not cdir.is_dir():
            return 0
        keep = keep or set()
        now, freed = time.time(), 0
        mine = f"bed_{os.getpid()}_"
        for f in list(cdir.glob("bed_*")) + list(cdir.glob("*.tmp.flac")):
            try:
                if os.path.abspath(str(f)) in keep:
                    continue
                age = now - f.stat().st_mtime
                if age > 3 * 3600 or (not f.name.startswith(mine) and age > 600):
                    sz = f.stat().st_size
                    f.unlink()
                    freed += sz
            except OSError:
                pass
        try:
            ms = sorted(cdir.glob("m_*.flac"), key=lambda p_: p_.stat().st_mtime, reverse=True)
        except OSError:
            ms = []
        tot = 0
        for f in ms:
            try:
                sz, age = f.stat().st_size, now - f.stat().st_mtime
                if os.path.abspath(str(f)) in keep:
                    tot += sz
                    continue
                if tot + sz > max_bytes or age > 14 * 86400:
                    f.unlink()
                    freed += sz
                else:
                    tot += sz
            except OSError:
                pass
        if freed > 50e6:
            self.log(f"music cache cleaned: {freed / 1e9:.2f} GB freed")
        return freed

    def _music_bed(self, mu: "MusicSettings", tracks: list[str], adur: float) -> str:
        """Music exactly as long as the video.  Longer track -> cut (with fade out at the end of the video).
        Shorter -> playlist of the other tracks (soft fade between them, no track twice before all were played)
        or the same track looped seamlessly (crossfaded loop point)."""
        if self._remember_lib:
            self.progress("music", 0.0, "")
        rng = random.Random((self._video_seed or 0) ^ 0x3051C)
        cdir = self.app_dir / "cache" / "music"
        cdir.mkdir(parents=True, exist_ok=True)
        order, kept = None, None
        fm = getattr(self, "keep_music", None)
        if fm and fm.get("first"):
            # ⟲ Again with "same music" (Arjun, 5 Nov 2026): the same track, from the same point
            nk = lambda p_: os.path.normcase(os.path.abspath(p_))
            hit = next((t for t in tracks if nk(t) == nk(fm["first"])), None) or \
                next((t for t in tracks if os.path.basename(t).lower() == os.path.basename(str(fm["first"])).lower()), None)
            if hit:
                rest = [t for t in sorted(tracks, key=natural_key) if t != hit]
                rng.shuffle(rest)
                order, kept = [hit] + rest, fm
                self._music_hold = None
            else:
                self.log(f"music: {os.path.basename(str(fm['first']))} is not in the music folder any more -> another track")
        if order is None:
            order = self._music_first(mu, tracks, rng)
        first = order[0]
        fdur = media_duration(self.ffprobe, first)
        start = 0.0
        if kept is not None and kept.get("start") is not None:
            start = max(0.0, min(float(kept["start"]), max(0.0, fdur - 5)))
        elif mu.random_start and fdur > 60:
            start = rng.uniform(0, max(0.0, min(fdur - 30, fdur * 0.6)))
        self.music_pick = {"first": first, "start": round(start, 3)}
        def prep(path: str, kind: str) -> str:
            st_ = os.stat(path)
            key = f"{zlib.crc32(f'{os.path.abspath(path)}|{st_.st_size}|{int(st_.st_mtime)}|{kind}|{round(mu.gap_sec, 1)}'.encode('utf-8')):08x}"
            out = str(cdir / f"m_{key}.flac")
            if os.path.exists(out):
                try:
                    os.utime(out, None)                # used now -> kept by the cache clean-up (newest first)
                except OSError:
                    pass
                return out
            d = media_duration(self.ffprobe, path)
            if kind == "loop" or mu.gap_sec < 0.3:
                # Arjun's way (19 Oct 2026): each track exactly as made, repeated / joined until the video is long enough -
                # no crossfade loop (the old loop filter failed on some MP3s and failed the whole video)
                fc = "[0:a]aformat=sample_rates=48000:channel_layouts=stereo[o]"
            else:                        # playlist piece: soft fade in / out
                g = max(0.3, mu.gap_sec)
                fc = (f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,afade=t=in:st=0:d={g:.2f},"
                      f"afade=t=out:st={max(0.0, d - g):.3f}:d={g:.2f}[o]")
            tmp = out + ".tmp.flac"
            try:
                subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-i", path, "-filter_complex", fc,
                                "-map", "[o]", "-c:a", "flac", tmp], check=True, **_popen_kwargs())
            except subprocess.CalledProcessError:
                # a music file that does not take the fade / loop: used plain - a video never fails because of its music
                self.log(f"music {os.path.basename(path)}: fade / loop not possible - used as it is")
                subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-i", path, "-map", "0:a:0",
                                "-af", "aformat=sample_rates=48000:channel_layouts=stereo", "-c:a", "flac", tmp],
                               check=True, **_popen_kwargs())
            os.replace(tmp, out)
            return out
        lst = []
        src_l = []                                 # 17 Dec 2026: (source file, in-point, kind, length) of every piece -
        total = -start                             # the bed can be made again straight from the music files
        self._music_extra = None
        n_per = max(0, int(getattr(mu, "tracks_per_video", 0) or 0))
        seg = max(0.0, float(getattr(mu, "switch_min", 0.0) or 0.0)) * 60.0
        if n_per >= 1:
            order = order[:n_per]                  # only N tracks in this video, in turn (rotation: unused ones first)
        if seg >= 30 and len(order) > 1 and mu.short_fill != "loop":
            # change the track every X minutes (Arjun, 12 Nov 2026): each track goes on where it stopped last time,
            # soft fade at every change; pieces are made for this video only (deleted when it is done)
            g = max(2.0, float(mu.gap_sec or 0.0))
            pos = {t: 0.0 for t in order}
            pos[first] = start
            durs = {t: (fdur if t == first else media_duration(self.ffprobe, t)) for t in order}
            total, i, names, k = 0.0, 0, [], 0
            in_order = getattr(mu, "order", "random") == "in_order"
            while total < adur + 5:
                t = order[i % len(order)]
                if i and i % len(order) == 0 and not in_order and len(order) > 2:
                    last = order[-1]
                    rng.shuffle(order)
                    if order[0] == last:
                        order[0], order[1] = order[1], order[0]
                    t = order[0]
                d = max(1.0, durs.get(t) or 1.0)
                s0 = pos.get(t, 0.0)
                if s0 + min(seg, d) > d + 0.5:
                    s0 = 0.0                       # the end of the track was reached last time -> from its start
                ln_ = min(seg, d - s0)
                if ln_ < 5:
                    s0, ln_ = 0.0, min(seg, d)
                pos[t] = s0 + ln_
                out = str(cdir / f"seg_{os.getpid()}_{threading.get_ident()}_{k:03d}.flac")
                gg = min(g, ln_ / 3)
                fc = (f"aformat=sample_rates=48000:channel_layouts=stereo,afade=t=in:st=0:d={gg:.2f},"
                      f"afade=t=out:st={max(0.0, ln_ - gg):.3f}:d={gg:.2f}")
                try:
                    subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{s0:.3f}", "-t", f"{ln_:.3f}",
                                    "-i", t, "-af", fc, "-c:a", "flac", out], check=True, **_popen_kwargs())
                except subprocess.CalledProcessError:
                    subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{s0:.3f}", "-t", f"{ln_:.3f}",
                                    "-i", t, "-map", "0:a:0", "-af", "aformat=sample_rates=48000:channel_layouts=stereo",
                                    "-c:a", "flac", out], check=True, **_popen_kwargs())
                self._bed_files = getattr(self, "_bed_files", []) + [out]
                lst.append(out)
                names.append(os.path.basename(t))
                d_ = max(1.0, media_duration(self.ffprobe, out) or ln_)
                src_l.append((out, 0.0, "as", d_))
                total += d_
                i += 1
                k += 1
            start = 0.0                            # the first piece already starts at the random point
        elif mu.short_fill == "loop" or len(order) == 1:
            piece = prep(first, "loop")
            pd = max(1.0, media_duration(self.ffprobe, piece))
            while total < adur + 5:
                lst.append(piece)
                src_l.append((first, 0.0, "as", pd))
                total += pd
            names = [os.path.basename(first)]
        else:
            i = 0
            names = []
            in_order = getattr(mu, "order", "random") == "in_order"
            while total < adur + 5:
                t = order[i % len(order)]
                if i and i % len(order) == 0 and not in_order:   # every track played once -> new order, never twice in a row
                    last = order[-1]
                    rng.shuffle(order)
                    if order[0] == last and len(order) > 1:
                        order[0], order[1] = order[1], order[0]
                    t = order[0]
                piece = prep(t, "fade")
                lst.append(piece)
                names.append(os.path.basename(t))
                d_ = media_duration(self.ffprobe, piece)
                src_l.append((t, 0.0, "fade" if mu.gap_sec >= 0.3 else "as", d_))
                total += d_
                i += 1
        lf = cdir / f"bed_{os.getpid()}_{threading.get_ident()}.txt"
        with open(lf, "w", encoding="utf-8") as f:
            for p_ in lst:
                f.write("file '" + os.path.abspath(p_).replace("\\", "/").replace("'", "'\\''") + "'\n")
        bed = str(cdir / f"bed_{os.getpid()}_{threading.get_ident()}.flac")
        r_ = subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                             "-ss", f"{start:.3f}", "-i", str(lf), "-t", f"{adur + 2:.3f}", "-c:a", "flac", bed],
                            **_popen_kwargs())
        if r_.returncode != 0:
            # 17 Dec 2026 (hill 2 '04' failed at the very end: the quick join of the music pieces gave ffmpeg error -22):
            # a video never fails because of its music -> the bed is made again straight from the music files
            err_ = " ".join(str(r_.stderr or "").split())[-240:]
            self.log(f"music: quick join of the pieces failed (ffmpeg {r_.returncode}: {err_ or 'no message'}) "
                     f"- making the music again straight from the music files")
            self._music_bed_direct(src_l, start, adur + 2, mu, bed, first)
        self._bed_files = getattr(self, "_bed_files", []) + [bed, str(lf)]     # deleted when the video is done
        self.music_cache_clean(keep={os.path.abspath(x) for x in lst + [bed, str(lf)]})
        uniq = list(dict.fromkeys(names))
        if n_per >= 1 and kept is None:
            self._music_extra = uniq               # the next video gets other tracks
        if n_per >= 1 or seg >= 30:
            self.log(f"music: {len(uniq)} track(s) in this video"
                     + (f" ({n_per} chosen)" if n_per else "")
                     + (f", the track changes every {seg / 60:g} min" if seg >= 30 and len(uniq) > 1 else
                        (", looped" if len(uniq) == 1 and len(lst) > 1 else "")))
        self.recipe["music"] = uniq[:6]
        self.log(f"music: {', '.join(uniq[:4])}{' …' if len(uniq) > 4 else ''} "
                 f"({'as made' if mu.style != 'polish' else 'polished'}, "
                 f"{(mu.volume_db if mu.style == 'polish' else getattr(mu, 'level_db', 0.0)):+.0f} dB"
                 f"{', ducks under the voice' if mu.duck else ''}{f', starts at {fmt_time(start)}' if start else ''})")
        return bed

    def _music_bed_direct(self, src_l: list, start: float, length: float, mu, bed: str, first: str) -> None:
        """17 Dec 2026: the music bed made straight from the music files (only the minutes the video needs are
        decoded - no hour-long cache files, no join list).  Last way: the first track looped."""
        def run(cmd):
            r = subprocess.run(cmd, **_popen_kwargs())
            if r.returncode != 0:
                raise RuntimeError(" ".join(str(r.stderr or "").split())[-240:] or f"ffmpeg {r.returncode}")
        ins, fcs, k, c = [], [], 0, 0.0
        end = start + length
        for (src, ss0, kind, d) in src_l:
            d = float(d or 0.0)
            if d <= 0:
                continue
            a, b = max(c, start), min(c + d, end)
            if b - a > 0.05:
                ss, ln = ss0 + (a - c), b - a
                ins += ["-ss", f"{ss:.3f}", "-t", f"{ln:.3f}", "-i", src]
                f = "aformat=sample_rates=48000:channel_layouts=stereo:sample_fmts=s16"
                g = max(0.3, float(getattr(mu, "gap_sec", 0.0) or 0.0))
                if kind == "fade" and ln > 3 * g:
                    if a - c < 0.01:
                        f += f",afade=t=in:st=0:d={g:.2f}"
                    if c + d - b < 0.01:
                        f += f",afade=t=out:st={ln - g:.3f}:d={g:.2f}"
                fcs.append(f"[{k}:a]{f},asetpts=PTS-STARTPTS[p{k}]")
                k += 1
            c += d
            if c >= end:
                break
        try:
            if not k:
                raise RuntimeError("no music pieces")
            fc = ";".join(fcs) + ";" + "".join(f"[p{i}]" for i in range(k)) + f"concat=n={k}:v=0:a=1[o]"
            run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", *ins, "-filter_complex", fc,
                 "-map", "[o]", "-t", f"{length:.3f}", "-c:a", "flac", bed])
            self.log(f"music: made straight from the music files ({k} piece(s)) - OK")
            return
        except Exception as e:
            self.log(f"music: straight way failed too ({e}) - using the first track looped")
        run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", first,
             "-map", "0:a:0", "-af", "aformat=sample_rates=48000:channel_layouts=stereo:sample_fmts=s16",
             "-t", f"{length:.3f}", "-c:a", "flac", bed])
        self.log(f"music: first track looped ({os.path.basename(first)}) - OK")

    def _audio_chain(self, project: Project, filters: list[str], aidx: int, adur: float) -> tuple[str, list[str]]:
        """Voice (+ optional random background music). Returns (map label, extra input args)."""
        rs, mu = project.render, project.music
        fade = ""
        keep = getattr(rs, "audio_keep", True)
        if not keep and rs.audio_fade_out and rs.audio_fade_out > 0 and adur > rs.audio_fade_out + 1:
            fade = f",afade=t=out:st={adur - rs.audio_fade_out:.3f}:d={rs.audio_fade_out:.3f}"
        extra: list[str] = []
        tracks = []
        if mu.enabled and mu.folder:
            tracks = [t for t in list_files(mu.folder, AUDIO_EXT) if os.path.basename(t) not in set(mu.skip or [])]
            # the voice itself is never used as background music (music folder = the voice folder by mistake)
            vp = getattr(self, "_voice_path", "") or ""
            if vp and tracks:
                nk = lambda p_: os.path.normcase(os.path.abspath(p_))
                before = len(tracks)
                tracks = [t for t in tracks if nk(t) != nk(vp)]
                if len(tracks) < before:
                    self.log("music: the voice file itself is in the music folder - it is not used as music"
                             + ("" if tracks else " (no other track there -> no background music)"))
        if tracks and not getattr(self, "keep_music", None):
            # 🎵 this track first: picked for this video (queue) or 🔒 locked for the channel (11 Nov 2026)
            want = (getattr(self, "force_music", None) or "").strip() or (getattr(project, "lib_music_lock", "") or "").strip()
            if want:
                hit = next((t for t in tracks if os.path.basename(t).lower() == os.path.basename(want).lower()), None)
                if hit:
                    self.keep_music = {"first": hit, "start": None}
                    self.log(f"music: {os.path.basename(hit)} first " + ("(picked for this video)" if getattr(self, "force_music", None) else "(locked for this channel)"))
                else:
                    self.log(f"music: {os.path.basename(want)} is not in the music folder -> another track")
        ln = ",loudnorm=I=-14:TP=-1.5:LRA=11" if (rs.loudnorm and not keep) else ""
        beds: list[tuple[str, bool]] = []          # (label, duck under voice)
        n_in = 0
        if tracks:
            bed = self._music_bed(mu, tracks, adur)
            extra += ["-i", bed]
            midx = aidx + 1 + n_in
            n_in += 1
            gdb = float(mu.volume_db) if mu.style == "polish" else float(getattr(mu, "level_db", 0.0) or 0.0)
            gain = 10 ** (gdb / 20.0)
            mfade = f"afade=t=in:st=0:d={max(0.0, mu.fade_in):.2f}"
            if mu.fade_out and adur > mu.fade_out + 1:
                mfade += f",afade=t=out:st={adur - mu.fade_out:.3f}:d={mu.fade_out:.2f}"
            eq = ",highpass=f=35,equalizer=f=2800:t=q:w=1.2:g=-3,equalizer=f=250:t=q:w=1:g=-1.5" if mu.style == "polish" else ""
            filters.append(f"[{midx}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration={adur:.3f}{eq},"
                           f"volume={gain:.4f},{mfade}[mus0]")
            beds.append(("mus0", bool(mu.duck)))
        if getattr(rs, "footage_sound", False) and getattr(self, "_audio_segs", None):
            fb = self._footage_audio_bed(self._audio_segs, adur, float(rs.ft_crossfade_sec) if rs.ft_crossfade else 0.0)
            if fb:
                extra += ["-i", fb]
                fidx = aidx + 1 + n_in
                n_in += 1
                fdb = max(-40.0, min(0.0, float(getattr(rs, "footage_sound_db", -20.0) or -20.0)))   # a wrong value -> -40..0
                rs.footage_sound_db = fdb
                fg = 10 ** (fdb / 20.0)
                filters.append(f"[{fidx}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration={adur:.3f},"
                               f"volume={fg:.4f}[fts0]")
                beds.append(("fts0", False))
                self.recipe["footage_sound"] = f"{getattr(rs, 'footage_sound_db', -20.0):+.0f} dB"
        if not beds:
            if fade or ln:
                filters.append(f"[{aidx}:a]aformat=sample_rates=48000:channel_layouts=stereo{ln}{fade}[aout]")
                return "[aout]", extra
            return f"{aidx}:a:0", extra
        ducks = [b_ for b_, d_ in beds if d_]
        if ducks:
            filters.append(f"[{aidx}:a]aformat=sample_rates=48000:channel_layouts=stereo{ln},asplit={1 + len(ducks)}[vox]"
                           + "".join(f"[vsc{i}]" for i in range(len(ducks))))
        else:
            filters.append(f"[{aidx}:a]aformat=sample_rates=48000:channel_layouts=stereo{ln}[vox]")
        labels, di = [], 0
        for lab, dk in beds:
            if dk:
                filters.append(f"[{lab}][vsc{di}]sidechaincompress=threshold=0.03:ratio=3:attack=150:release=1200:makeup=1[{lab}d]")
                labels.append(f"{lab}d")
                di += 1
            else:
                labels.append(lab)
        filters.append("[vox]" + "".join(f"[{l_}]" for l_ in labels) +
                       f"amix=inputs={1 + len(labels)}:duration=first:dropout_transition=3:normalize=0{fade}[aout]")
        return "[aout]", extra

    def _footage_audio_bed(self, segs: list[dict], adur: float, D: float = 0.0) -> str:
        """The footage's own sound, in the same order as the picture (silence where a clip has none)."""
        try:
            cdir = self.app_dir / "cache" / "music"
            cdir.mkdir(parents=True, exist_ok=True)
            out = str(cdir / f"ftsound_{os.getpid()}_{threading.get_ident()}.wav")
            args, flt, n = [], [], 0
            for i, sg in enumerate(segs):
                ln_ = float(sg["length"]) - (D if i < len(segs) - 1 else 0.0)
                if ln_ <= 0.05:
                    continue
                has_a = False
                if not sg.get("is_image"):
                    r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                        "-of", "csv=p=0", sg["path"]], **_popen_kwargs())
                    has_a = bool((r.stdout or "").strip())
                if has_a:
                    args += ["-ss", f"{sg['start']:.3f}", "-t", f"{ln_:.3f}", "-i", sg["path"]]
                    flt.append(f"[{n}:a]aformat=sample_rates=48000:channel_layouts=stereo,apad,atrim=duration={ln_:.3f}[s{n}]")
                else:
                    args += ["-f", "lavfi", "-t", f"{ln_:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
                    flt.append(f"[{n}:a]anull[s{n}]")
                n += 1
            if not n:
                return ""
            flt.append("".join(f"[s{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[o]")
            subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error"] + args +
                           ["-filter_complex", ";".join(flt), "-map", "[o]", "-t", f"{adur + 1:.3f}", out],
                           check=True, **_popen_kwargs())
            return out
        except Exception as e:
            self.log(f"footage sound skipped: {e}")
            return ""

    def assemble(self, loop_path: str, loop_len: float, audio_path: str, out_path: str,
                 project: Project, workdir: str) -> float:
        rs = project.render
        adur = media_duration(self.ffprobe, audio_path)
        if adur <= 0:
            raise RuntimeError("Audio duration is zero: " + audio_path)
        self._video_dur = adur
        reps = int(math.ceil(adur / loop_len)) + 1
        lst = os.path.join(workdir, "loop_list.txt")
        lp = os.path.abspath(loop_path).replace("\\", "/").replace("'", "'\\''")
        with open(lst, "w", encoding="utf-8") as f:
            for _ in range(reps):
                f.write(f"file '{lp}'\n")
        filters: list[str] = []
        amap, extra_in = self._audio_chain(project, filters, 1, adur)
        args = ["-f", "concat", "-safe", "0", "-i", lst, "-i", audio_path] + extra_in
        if filters:
            args += ["-filter_complex", ";".join(filters)]
        args += ["-map", "0:v:0", "-map", amap, "-t", f"{adur:.3f}",
                 "-c:v", "copy"] + self._acodec(project, audio_path, amap) + [
                 "-movflags", "+faststart", "-video_track_timescale", "90000", out_path]
        self.log(f"assembling final: {fmt_time(adur)} (loop x{reps}, stream copy)")
        self._run(args, adur, "final")
        return adur

    # ------------------------------------------------------------------ unique mode
    # ---- each channel has its OWN footage (Arjun's rule): a folder used by one channel is never used by another
    def _footage_owner_check(self, project: Project, footage: list[str]) -> None:
        ch = self.channel or "default"
        if getattr(self, "_preview_still", False) or ch in ("", "default"):
            return
        def key(p_):
            d_ = os.path.dirname(os.path.abspath(p_))
            if os.path.basename(d_).lower() == "_used":
                d_ = os.path.dirname(d_)
            return os.path.normcase(os.path.normpath(d_))
        folders = {key(f) for f in footage}
        if getattr(project, "footage_folder", ""):
            folders.add(os.path.normcase(os.path.normpath(os.path.abspath(project.footage_folder))))
        f_ = self.app_dir / "data" / "footage_owner.json"
        try:
            own = json.loads(f_.read_text(encoding="utf-8"))
        except Exception:
            own = {}
        live = {p_.stem for p_ in (self.app_dir / "presets").glob("*.json")}
        changed = False
        for d_ in sorted(folders):
            o = own.get(d_)
            if o and o != ch and o in live:
                raise RuntimeError(f"This footage belongs to channel '{o}': {d_}. Each channel uses only its own footage - "
                                   f"give '{ch}' its own footage folder. (Har channel ko afnai footage matra.)")
            if o != ch:
                own[d_] = ch
                changed = True
        if changed:
            try:
                f_.parent.mkdir(exist_ok=True)
                tmp = f_.with_suffix(".tmp")
                tmp.write_text(json.dumps(own, indent=1, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, f_)
            except Exception as e:
                self.log(f"footage owner list not saved: {e}")

    def _cursor_file(self) -> Path:
        d = self.app_dir / "data"
        d.mkdir(exist_ok=True)
        return d / "footage_cursor.json"

    def load_cursor(self) -> dict:
        try:
            return json.loads(self._cursor_file().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_cursor(self, cur: dict) -> None:
        self._cursor_file().write_text(json.dumps(cur, indent=2), encoding="utf-8")

    # ---- footage record (Arjun, 20 Oct 2026): every footage folder keeps its own record of what was used -
    # "footage_record.json" (+ a readable .txt). It travels with the footage (another PC / app copy / folder moved),
    # so the next video always starts after the used part + the 1-2 min gap, without cutting the file.
    RECORD_JSON = "footage_record.json"
    RECORD_TXT = "footage_record.txt"

    @staticmethod
    def _rec_dir(f: str) -> str:
        d = os.path.dirname(os.path.abspath(f))
        if os.path.basename(d).lower() == "_used":
            d = os.path.dirname(d)
        return d

    def read_record(self, folder: str, strict: bool = False):
        """The folder's record. strict: returns None when the file is there but cannot be read right now (another
        thread / app is writing it) - the caller then must NOT write, or the record's history would be lost."""
        p = os.path.join(folder, self.RECORD_JSON)
        if not os.path.exists(p):
            return {}
        last = None
        for _k in range(4):
            try:
                with open(p, encoding="utf-8") as fh:
                    r = json.load(fh)
                return r if isinstance(r, dict) else ({} if not strict else None)
            except Exception as e:
                last = e
                time.sleep(0.25)
        if strict:
            self.log(f"footage record could not be read ({last}) - left as it is, nothing overwritten")
            return None
        return {}

    def write_records(self, footage: list[str], c: dict, entry: Optional[dict] = None) -> None:
        """Write the position of cursor c into the record of every footage folder (+ one history line)."""
        with _REC_LOCK:
            self._write_records(footage, c, entry)

    def _write_records(self, footage: list[str], c: dict, entry: Optional[dict] = None) -> None:
        try:
            order = list(c.get("order") or sorted(footage))
            idx, off = int(c.get("index", 0)), float(c.get("offset", 0.0))
            nk = lambda p_: os.path.normcase(os.path.abspath(p_))
            pos = {nk(f): i for i, f in enumerate(order)}
            by_dir: dict = {}
            for f in footage:
                by_dir.setdefault(self._rec_dir(f), []).append(f)
            for d_, files in by_dir.items():
                r = self.read_record(d_, strict=True)
                if r is None:
                    continue                             # never overwrite a record we could not read
                fl = r.get("files") if isinstance(r.get("files"), dict) else {}
                for f in files:
                    if not os.path.exists(f) or Path(f).suffix.lower() in IMAGE_EXT:
                        continue
                    dur = self.duration(f)
                    i = pos.get(nk(f), 10 ** 9)
                    used = dur if i < idx else (off if i == idx else 0.0)
                    fl[os.path.basename(f)] = {"size": os.path.getsize(f), "duration": round(dur, 3),
                                               "used_until": round(max(0.0, min(dur, used)), 3),
                                               "fresh_left": round(max(0.0, dur - used), 3)}
                for k in list(fl):                       # files that left the folder (cut / moved / deleted)
                    if not os.path.exists(os.path.join(d_, k)):
                        fl.pop(k, None)
                hist = r.get("history") if isinstance(r.get("history"), list) else []
                if entry:
                    e_ = dict(entry)
                    e_["used"] = [{k: v for k, v in u.items() if k != "path"} for u in entry.get("used", [])
                                  if not u.get("path") or self._rec_dir(u["path"]) == d_]
                    if e_["used"] or not entry.get("used"):
                        hist.append(e_)
                hist = hist[-500:]
                rec = {"app": "Arjun Ambient Video Maker", "kind": "footage record", "version": 1,
                       "updated": time.strftime("%Y-%m-%d %H:%M:%S"), "round": int(c.get("round", 0)),
                       "files": fl, "history": hist}
                tmp = os.path.join(d_, self.RECORD_JSON + ".tmp")
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(rec, fh, indent=1, ensure_ascii=False)
                os.replace(tmp, os.path.join(d_, self.RECORD_JSON))
                self._write_txt(d_, rec)
        except Exception as e:
            self.log(f"footage record not written: {e}")

    def _write_txt(self, d_: str, rec: dict) -> None:
        """the readable footage_record.txt from a record"""
        fl = rec.get("files") or {}
        hist = rec.get("history") or []
        lines = ["FOOTAGE RECORD - Arjun Ambient Video Maker", f"updated {rec.get('updated', '')}", "",
                 "file | used until | fresh left | size"]
        for k in sorted(fl):
            v = fl[k]
            lines.append(f"{k} | used until {fmt_time(float(v.get('used_until', 0) or 0))} | "
                         f"fresh {fmt_time(float(v.get('fresh_left', 0) or 0))} | {v.get('size', '')}")
        lines += ["", "Before every video 1-2 min are thrown away, so a video never starts where the last one ended.",
                  "", "videos (newest last):"]
        for h in hist[-200:]:
            us = ", ".join(f"{u.get('file')} {fmt_time(u.get('from', 0))}-{fmt_time(u.get('to', 0))}" for u in h.get("used", []))
            if h.get("from_record"):
                lines.append(f"{h.get('date', '')} | record loaded from {h['from_record']}")
                continue
            if h.get("note"):
                lines.append(f"{h.get('date', '')} | {h['note']}".strip(" |"))
                continue
            sk = f" | {h['skipped_first']:.0f} s skipped first" if h.get("skipped_first") else ""
            lines.append(f"{h.get('date', '')} | {h.get('video', '')}{sk} | {us} | ended at {h.get('ended_at') or h.get('next', '')}")
        with open(os.path.join(d_, self.RECORD_TXT), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    def repair_records(self, footage: list[str]) -> None:
        """Arjun (20 Oct 2026): one of the two record files deleted by mistake -> made again at once from the other
        (.json -> .txt, .txt -> .json; the .txt history lines are kept as they are)"""
        with _REC_LOCK:
            for d_ in sorted({self._rec_dir(f) for f in footage if Path(f).suffix.lower() not in IMAGE_EXT}):
                pj, pt = os.path.join(d_, self.RECORD_JSON), os.path.join(d_, self.RECORD_TXT)
                hj, ht = os.path.exists(pj), os.path.exists(pt)
                try:
                    if hj and not ht:
                        rec = self.read_record(d_, strict=True)
                        if rec:
                            self._write_txt(d_, rec)
                            self.log("footage record: footage_record.txt was missing - made again from the .json")
                    elif ht and not hj:
                        fl = {}
                        for k, v in self._read_txt_record(d_).items():
                            fp = os.path.join(d_, k)
                            if os.path.isfile(fp):
                                dur = self.duration(fp)
                                u = min(dur, float(v.get("used_until", 0) or 0))
                                fl[k] = {"size": os.path.getsize(fp), "duration": round(dur, 3), "used_until": round(u, 3),
                                         "fresh_left": round(max(0.0, dur - u), 3)}
                        hist = []
                        with open(pt, encoding="utf-8", errors="replace") as fh:
                            txt = fh.read()
                        if "videos (newest last):" in txt:
                            for ln in txt.split("videos (newest last):", 1)[1].splitlines():
                                ln = ln.strip()
                                if ln:
                                    hist.append({"date": "", "note": ln, "used": []})
                        rec = {"app": "Arjun Ambient Video Maker", "kind": "footage record", "version": 1,
                               "updated": time.strftime("%Y-%m-%d %H:%M:%S"), "round": 0, "files": fl, "history": hist}
                        tmp = pj + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as fh:
                            json.dump(rec, fh, indent=1, ensure_ascii=False)
                        os.replace(tmp, pj)
                        self.log("footage record: footage_record.json was missing - made again from the .txt")
                except Exception as e:
                    self.log(f"footage record could not be repaired: {e}")

    def _read_txt_record(self, folder: str) -> dict:
        """footage_record.txt only (no .json next to it - e.g. copied by hand): 'name | used until H:MM:SS' lines"""
        p = os.path.join(folder, self.RECORD_TXT)
        out: dict = {}
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    m = re.match(r"\s*(.+?)\s*\|\s*used until\s*([0-9:.]+)", ln)
                    if m:
                        sec = 0.0
                        for part in m.group(2).split(":"):
                            sec = sec * 60 + float(part or 0)
                        out[os.path.basename(m.group(1))] = {"used_until": sec}
        except Exception:
            return {}
        return out

    def _carry_cursor(self, footage: list[str], allc: dict) -> Optional[dict]:
        """Arjun (20 Oct 2026): a footage folder was ADDED (or a cut copy replaced a file): the footage set is new, but
        the old footage keeps its place - it goes on where it stopped, the new footage comes after it. Never back."""
        nk = lambda p_: os.path.normcase(os.path.abspath(p_))
        have = {nk(f): f for f in footage}
        best, best_n = None, 0
        for k_, c_ in allc.items():
            order = c_.get("order") or []
            if not order or not isinstance(c_, dict):
                continue
            present = [x for x in order if nk(x) in have]
            # the old set must be (almost) inside the new one: an added folder / a replaced file
            if len(present) >= max(1, len(order) - 1) and len(present) > best_n and (len(present) < len(have) or k_ != ""):
                best, best_n = c_, len(present)
        if not best:
            return None
        order = list(best["order"])
        idx, off = int(best.get("index", 0)), float(best.get("offset", 0.0))
        cur_file = order[idx] if idx < len(order) else None
        kept = [x for x in order if nk(x) in have]
        if cur_file is not None and nk(cur_file) not in have:
            off = 0.0                                  # the current file is gone (cut copy): its next one from the start
        new_idx = sum(1 for x in order[:idx] if nk(x) in have)
        kn = {nk(x) for x in kept}
        new_order = [have[nk(x)] for x in kept] + sorted(f for f in footage if nk(f) not in kn)
        if new_idx == 0 and off < 0.5 and int(best.get("index", 0)) == 0:
            return None                                # nothing used yet - a normal new start
        self.log(f"footage added: the old footage goes on where it stopped, the new footage comes after it")
        return {"order": new_order, "index": new_idx, "offset": off if new_idx < len(new_order) else 0.0,
                "round": int(best.get("round", 0))}

    def sync_records(self, footage: list[str]) -> Optional[dict]:
        """Read the footage folders' records; if a record is further than the app's own position (footage used on
        another PC / app copy, or a record loaded by hand), the app continues from the record. Returns the cursor."""
        try:
            files = [f for f in footage if Path(f).suffix.lower() not in IMAGE_EXT]
            if not files:
                return None
            self.repair_records(files)
            key = "|".join(sorted(os.path.abspath(f) for f in footage))
            allc = self.load_cursor()
            c = allc.get(key)
            if not c:
                c = self._carry_cursor(footage, allc)
                if c:
                    allc[key] = c
                    self.save_cursor(allc)
            if c and int(c.get("round", 0)) > 0:
                return c
            order = list(c["order"]) if c and c.get("order") else sorted(footage)
            used: dict = {}
            recs: dict = {}
            for f in files:
                d_ = self._rec_dir(f)
                if d_ not in recs:
                    recs[d_] = self.read_record(d_).get("files") or self._read_txt_record(d_) or {}
                v = recs[d_].get(os.path.basename(f))
                if not isinstance(v, dict):
                    continue
                try:
                    if v.get("size") is not None and int(v["size"]) != os.path.getsize(f):
                        continue                         # the file was changed (cut / replaced) - record is old
                    used[os.path.normcase(os.path.abspath(f))] = float(v.get("used_until", 0) or 0)
                except (OSError, TypeError, ValueError):
                    continue
            if not used:
                if c and (int(c.get("index", 0)) > 0 or float(c.get("offset", 0)) > 0.5):
                    self.write_records(footage, c)       # no record in the folder yet -> write the app's position there
                return c
            nk = lambda p_: os.path.normcase(os.path.abspath(p_))
            r_idx, r_off = len(order), 0.0
            for i, f in enumerate(order):
                u = used.get(nk(f), 0.0)
                d = 12.0 if Path(f).suffix.lower() in IMAGE_EXT else self.duration(f)
                if u < d - 1.0:
                    r_idx, r_off = i, u
                    break
            cur = (int(c.get("index", 0)), float(c.get("offset", 0.0))) if c else (0, 0.0)
            if (r_idx, r_off) > (cur[0], cur[1] + 0.5):
                c = {"order": order, "index": r_idx, "offset": r_off, "round": int((c or {}).get("round", 0))}
                allc[key] = c
                self.save_cursor(allc)
                f_ = order[r_idx] if r_idx < len(order) else ""
                self.log(f"footage record found: continuing after the used part"
                         f"{(' - ' + os.path.basename(f_) + ' from ' + fmt_time(r_off)) if f_ else ' (all used)'}")
            return c
        except Exception as e:
            self.log(f"footage record not read: {e}")
            return None

    def _cursor_for(self, footage: list[str], seed: Optional[int]) -> dict:
        """Cursor is keyed by the footage set; a new set starts at the beginning."""
        key = "|".join(sorted(os.path.abspath(f) for f in footage))
        self.sync_records(footage)
        allc = self.load_cursor()
        c = allc.get(key)
        if not c or c.get("index", 0) >= len(c.get("order", [])):
            order = sorted(footage)
            if c:  # finished a full round -> shuffle for the next round
                rng = random.Random(seed)
                rng.shuffle(order)
                rnd = int(c.get("round", 0)) + 1
            else:
                rnd = 0
            c = {"order": order, "index": 0, "offset": 0.0, "round": rnd}
            allc[key] = c
        return c

    def _store_cursor(self, footage: list[str], c: dict) -> None:
        key = "|".join(sorted(os.path.abspath(f) for f in footage))
        allc = self.load_cursor()
        allc[key] = c
        self.save_cursor(allc)

    def fresh_footage_left(self, footage: list[str]) -> float:
        """Seconds of footage not used yet in the current round."""
        key = "|".join(sorted(os.path.abspath(f) for f in footage))
        self.sync_records(footage)
        c = self.load_cursor().get(key) or {"order": sorted(footage), "index": 0, "offset": 0.0}
        order, idx, off = c["order"], int(c["index"]), float(c["offset"])
        total = 0.0
        for i, f in enumerate(order):
            if i < idx:
                continue
            d = 12.0 if Path(f).suffix.lower() in IMAGE_EXT else self.duration(f)
            total += max(0.0, d - (off if i == idx else 0.0))
        if Engine._DUR_DIRTY[1]:
            self._dur_save()
        return total

    def _frame_gray(self, path: str, t: float):
        try:
            p_ = subprocess.run([self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}",
                                 "-i", path, "-frames:v", "1", "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "-"],
                                capture_output=True, timeout=60, **_nowin())
            return p_.stdout if len(p_.stdout) == 64 * 36 else None
        except Exception:
            return None

    def _same_scene(self, a_path: str, a_t: float, b_path: str, b_t: float) -> bool:
        """Is the picture at a_t (end of one file) the same scene as at b_t (start of the next)?  Cached."""
        cf = self.app_dir / "data" / "shots" / "joins.json"
        key = f"{os.path.abspath(a_path)}|{a_t:.1f}|{os.path.abspath(b_path)}|{b_t:.1f}"
        try:
            cache = json.loads(cf.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
        if key in cache:
            return bool(cache[key])
        fa, fb = self._frame_gray(a_path, a_t), self._frame_gray(b_path, b_t)
        same = False
        if fa and fb:
            ma, mb = sum(fa) / len(fa), sum(fb) / len(fb)
            d = sum(abs((x - ma) - (y - mb)) for x, y in zip(fa, fb)) / len(fa)
            same = d < 14.0                      # shape of the picture matches (brightness shift ignored)
        cache[key] = same
        try:
            cf.parent.mkdir(parents=True, exist_ok=True)
            tmp = cf.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache), encoding="utf-8")
            os.replace(tmp, cf)
        except Exception:
            pass
        return same

    def _src_fps(self, path: str) -> float:
        """the clip's frame rate (cached); 30 when it can't be read"""
        cache = self.__dict__.setdefault("_fps_cache", {})
        if path not in cache:
            try:
                r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=r_frame_rate", "-of", "csv=p=0", path], capture_output=True, text=True, timeout=30)
                a_, b_ = (r.stdout.strip().split("/") + ["1"])[:2]
                cache[path] = float(a_) / float(b_ or 1)
            except Exception:
                cache[path] = 30.0
        return cache[path]

    def plan_unique(self, footage: list[str], need: float, c: dict, allow_repeat: bool = False,
                    dedupe: bool = False, partial: bool = False) -> list[dict]:
        """Take `need` seconds of footage from the cursor, straight through, across files."""
        if getattr(self, "_cut_rule", None):
            return self._plan_cut_pieces(footage, need, c, allow_repeat, partial)
        segs: list[dict] = []
        order, idx, off = c["order"], int(c["index"]), float(c["offset"])
        left = need
        guard = 0
        while left > 0.05 and guard < 10000:
            guard += 1
            if idx >= len(order):
                if partial and not allow_repeat:
                    break                                  # caller only wants to know how much fresh footage there is
                if not allow_repeat:
                    raise RuntimeError(f"Not enough fresh footage: need {fmt_time(need)}, only {fmt_time(need - left)} left. "
                                       "Add more footage (or reset the footage position).")
                self.log("footage round finished -> starting the next round (shuffled)")
                rng = random.Random(zlib.crc32((str(c.get("round", 0)) + "|" + "|".join(order)).encode("utf-8")))   # same plan on a resume
                order = order[:]
                rng.shuffle(order)
                idx, off = 0, 0.0
                c["round"] = int(c.get("round", 0)) + 1
            f = order[idx]
            is_img = Path(f).suffix.lower() in IMAGE_EXT
            d = 12.0 if is_img else self.duration(f)
            if d - off < 1.0:
                idx, off = idx + 1, 0.0
                continue
            if dedupe and segs and off < 0.01 and not is_img and not segs[-1].get("is_image") and segs[-1]["path"] != f:
                pv = segs[-1]
                if self._same_scene(pv["path"], pv["start"] + pv["length"] - 0.4, f, 0.4):
                    cuts = [x for x in self.detect_cuts(f, 0.0, min(d, 90.0)) if x > 0.5]
                    if cuts:
                        off = cuts[0] + 0.04
                        self.log(f"same scene where {os.path.basename(pv['path'])} joins {os.path.basename(f)} - "
                                 f"skipped its first {off:.1f}s")
                        if d - off < 1.0:
                            idx, off = idx + 1, 0.0
                            continue
            take = min(left, d - off)
            segs.append({"path": f, "start": off, "length": take, "is_image": is_img})
            left -= take
            off += take
            if off >= d - 0.5:
                idx, off = idx + 1, 0.0
        c["order"], c["index"], c["offset"] = order, idx, off
        if not segs:
            raise RuntimeError("No usable footage found.")
        return segs

    def _plan_cut_pieces(self, footage: list[str], need: float, c: dict, allow_repeat: bool = False,
                         partial: bool = False) -> list[dict]:
        """31 Dec 2026 (Arjun's randomizer rule for Muse): random 1-5 s pieces.  Four clips are open at a time and
        take turns, so every cut shows another clip; each piece starts at a random free place inside its clip (pieces
        never overlap), a clip gives about one piece per 6 s of its length, then the next fresh clip comes in."""
        a, b, rng = self._cut_rule
        order, idx = c["order"], int(c["index"])
        segs: list[dict] = []
        win: list[dict] = []
        left, last, guard = need, None, 0

        def fill():
            nonlocal idx, order
            while len(win) < 4:
                if idx >= len(order):
                    if partial and not allow_repeat:
                        return
                    if not allow_repeat:
                        if win:
                            return
                        raise RuntimeError(f"Not enough fresh footage: need {fmt_time(need)}, only "
                                           f"{fmt_time(need - left)} left. Add more footage.")
                    self.log("footage round finished -> starting the next round (shuffled)")
                    r2 = random.Random(zlib.crc32((str(c.get("round", 0)) + "|" + "|".join(order)).encode("utf-8")))
                    order = order[:]
                    r2.shuffle(order)
                    idx = 0
                    c["round"] = int(c.get("round", 0)) + 1
                f = order[idx]
                idx += 1
                is_img = Path(f).suffix.lower() in IMAGE_EXT
                d = 12.0 if is_img else self.duration(f)
                if d < a + 0.2:
                    continue
                win.append({"path": f, "d": d, "img": is_img, "used": [], "n": max(1, min(3, int(d // 8)))})

        while left > 0.05 and guard < 200000:
            guard += 1
            fill()
            if not win:
                break
            pick = [w for w in win if w["path"] != last] or win
            w = rng.choice(pick)
            ln = min(left, rng.uniform(a, b), w["d"] - 0.2)
            if left - ln < a and left > ln:            # never leave a sliver shorter than the shortest cut
                ln = left if left <= b else ln - (a - (left - ln))
            ln = max(min(ln, w["d"] - 0.2), 0.3)
            st = None
            if w["img"]:
                st = 0.0
            else:
                for _ in range(24):
                    s0 = rng.uniform(0.1, max(0.1, w["d"] - ln - 0.1))
                    if all(s0 + ln <= u0 - 0.2 or s0 >= u1 + 0.2 for u0, u1 in w["used"]):
                        st = s0
                        break
            if st is None:
                win.remove(w)
                continue
            w["used"].append((st, st + ln))
            w["n"] -= 1
            segs.append({"path": w["path"], "start": st, "length": ln, "is_image": w["img"]})
            left -= ln
            last = w["path"]
            if w["n"] <= 0:
                win.remove(w)
        c["order"], c["index"], c["offset"] = order, idx, 0.0
        if not segs:
            raise RuntimeError("No usable footage found.")
        self.log(f"random cuts: {len(segs)} pieces of {a:.0f}-{b:.0f} s from {len({s['path'] for s in segs})} clips")
        return segs

    # ---- shot changes (cached per footage file - 20 channels on the same footage scan it only once)
    def _scene_cache(self, path: str) -> Path:
        st_ = os.stat(path)
        key = f"{abs(hash((os.path.abspath(path), st_.st_size))) & 0xFFFFFFFFFF:010x}"
        d = self.app_dir / "data" / "shots"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{key}.json"

    def detect_cuts(self, path: str, start: float, end: float, thr: float = 0.32) -> list[float]:
        """Shot changes between start and end (seconds in the file)."""
        if Path(path).suffix.lower() in IMAGE_EXT or end - start < 1.0:
            return []
        cf = self._scene_cache(path)
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
        except Exception:
            data = {"ranges": [], "cuts": []}
        ranges = sorted(data.get("ranges", []))
        missing, pos = [], start
        for a, b in ranges:
            if b <= pos:
                continue
            if a > pos:
                missing.append((pos, min(a, end)))
            pos = max(pos, b)
            if pos >= end:
                break
        if pos < end:
            missing.append((pos, end))
        missing = [(a, b) for a, b in missing if b - a > 0.5]
        if missing:
            cuts = set(data.get("cuts", []))
            for a, b in missing:
                self._check()
                a0 = max(0.0, a - 1.0)
                cmd = [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", "-threads", "0",
                       "-ss", f"{a0:.3f}", "-t", f"{b - a0 + 0.5:.3f}", "-i", path,
                       "-vf", "scale=160:-2,scdet=threshold=100,metadata=print", "-an", "-f", "null", "-"]
                self.log(f"finding shot changes: {os.path.basename(path)} {fmt_time(a)}-{fmt_time(b)} (once per footage)")
                try:
                    import statistics
                    p = subprocess.run(cmd, timeout=max(600, int((b - a) * 2)), **_popen_kwargs())
                    vals, tt = [], None
                    for line in (p.stderr or "").splitlines():
                        m = re.search(r"pts_time:([0-9.]+)", line)
                        if m:
                            tt = float(m.group(1))
                            continue
                        m = re.search(r"lavfi\.scd\.mafd=([0-9.]+)", line)
                        if m and tt is not None:
                            vals.append((a0 + tt, float(m.group(1))))
                    last = -9.0
                    for i, (tv, v) in enumerate(vals):
                        w = [x for _, x in vals[max(0, i - 15):i] + vals[i + 1:i + 16]]
                        med = statistics.median(w) if w else 0.0
                        # a cut = one frame that changes far more than the frames around it
                        if v > max(1.5, 5 * med + 0.5) and tv - last > 1.0:
                            cuts.add(round(tv, 3))
                            last = tv
                except Exception as e:
                    self.log(f"shot scan failed ({e}) - no transitions there")
                ranges.append([a, b])
            ranges.sort()
            merged = []
            for a, b in ranges:
                if merged and a <= merged[-1][1] + 0.01:
                    merged[-1][1] = max(merged[-1][1], b)
                else:
                    merged.append([a, b])
            data = {"ranges": merged, "cuts": sorted(cuts)}
            try:
                tmp = cf.with_suffix(".tmp")
                tmp.write_text(json.dumps(data), encoding="utf-8")
                os.replace(tmp, cf)
            except OSError:
                pass
        return [t for t in data.get("cuts", []) if start + 0.05 < t < end - 0.05]

    def _shot_pieces(self, segs: list[dict], D: float) -> list[dict]:
        """Split footage pieces at shot changes so every shot can dissolve into the next one."""
        out = []
        min_len = 2 * D + 0.4
        for s in segs:
            if s.get("is_image"):
                out.append(dict(s))
                continue
            end = s["start"] + s["length"]
            cuts = self.detect_cuts(s["path"], s["start"], end)
            a = s["start"]
            for t in cuts:
                if t - a < min_len or end - t < min_len:
                    continue                      # too short a shot - keep it inside the neighbour piece
                out.append({**s, "start": a, "length": t - a})
                a = t
            out.append({**s, "start": a, "length": end - a})
        return [p for p in out if p["length"] >= min_len or p.get("is_image")]   # tiny scraps can't dissolve

    def next_keyframe(self, path: str, t: float, window: float = 30.0) -> Optional[float]:
        cmd = [self.ffprobe, "-v", "error", "-skip_frame", "nokey", "-select_streams", "v:0", "-show_entries",
               "frame=pts_time", "-of", "csv=p=0", "-read_intervals", f"{t:.3f}%+{window:.1f}", path]
        try:
            p = subprocess.run(cmd, timeout=300, **_popen_kwargs())
        except Exception:
            return None
        for line in (p.stdout or "").splitlines():
            line = line.strip().strip(",")
            try:
                v = float(line)
            except ValueError:
                continue
            if v >= t - 0.001:
                return v
        return None

    @staticmethod
    def _remove_retry(f: str, tries: int = 6) -> bool:
        """Windows keeps a file locked for a moment after ffmpeg/ffprobe closed it -> try again a few times."""
        for k in range(tries):
            try:
                os.remove(f)
                return True
            except FileNotFoundError:
                return True
            except OSError:
                time.sleep(1.0 + k)
        return False

    def _retire(self, f: str) -> bool:
        """A used footage file leaves the footage folder: moved into "<its folder>\\_used\\" (never deleted here -
        the Footage page has "Send _used to the Recycle Bin").  Windows may hold a file for a moment after ffmpeg."""
        dst_dir = Path(f).parent / "_used"
        try:
            dst_dir.mkdir(exist_ok=True)
        except Exception as e:
            self.log(f"could not make the _used folder: {e}")
            return False
        dst = dst_dir / Path(f).name
        k = 1
        while dst.exists():
            k += 1
            dst = dst_dir / f"{Path(f).stem} ({k}){Path(f).suffix}"
        for k in range(6):
            try:
                os.replace(f, dst)
                self.log(f"used footage moved to _used: {os.path.basename(f)}")
                self._dur_cache.pop(f, None)
                return True
            except FileNotFoundError:
                return True
            except OSError:
                time.sleep(1.0 + k)
        self.log(f"could not move {os.path.basename(f)} (still open?) - it is never used again anyway")
        return False

    def move_used_footage(self, footage: list[str], c: dict) -> list[str]:
        """Fully used footage files -> "_used" folder; the file being played stays (its position is kept)."""
        return self.trim_used_footage(footage, c, cut=False)

    def trim_used_footage(self, footage: list[str], c: dict, cut: bool = True, force: bool = False,
                          bin_fn=None) -> list[str]:
        """Fully used files -> "_used" folder; with cut: the used part of the current file is cut off too (stream copy,
        the old file -> "_used").  Nothing is ever deleted for good.  Returns the new footage list."""
        order, idx, off = list(c["order"]), int(c["index"]), float(c["offset"])
        removed: list[str] = []
        keep_off = 0.0
        retire = self._retire
        if bin_fn is not None:                # after the videos: used footage -> Recycle Bin (never deleted for good)
            def retire(f_):
                try:
                    res = bin_fn(f_)
                    if res:
                        self.log(("used footage deleted for good: " if res == "deleted" else "used footage -> Recycle Bin: ")
                                 + os.path.basename(f_))
                        self._dur_cache.pop(f_, None)
                        return True
                except Exception:
                    pass
                return self._retire(f_)
        for f in order[:idx]:
            if retire(f):
                removed.append(f)
        new_order = [f for f in order[idx:]]
        if not cut:
            if not removed:
                return footage                       # nothing fully used yet -> cursor untouched
            keep_off = off
        elif idx < len(order) and off > 0.5 and Path(order[idx]).suffix.lower() not in IMAGE_EXT:
            f = order[idx]
            kf = self.next_keyframe(f, off) or off
            d = self.duration(f)
            if d - kf < 1.0:
                if retire(f):
                    removed.append(f)
                    new_order.pop(0)
            elif kf < max(1800.0, d * 0.25) and not force:
                # only a small part used: cutting would copy the whole big file again (slow, wears the disk).
                # The footage position already makes sure it is never reused - cut later when more is used.
                self.log(f"footage trim skipped for now ({fmt_time(kf)} used of {fmt_time(d)}) - position is kept")
                if not removed:
                    return footage                   # cursor untouched -> continues exactly where it stopped
                keep_off = off
            else:
                # Arjun (20 Oct 2026): the used part goes away, the fresh rest stays in the SAME folder under the SAME
                # name as the footage (no "[rest]" names). Made into a temp file first, checked, then the old file goes
                # to the Recycle Bin (too big -> "_used") and the temp file takes the footage's name.
                stem = _REST_RE.sub("", Path(f).stem)
                final = Path(f).with_name(stem + Path(f).suffix)
                tmp = Path(f).with_name(f".{stem}.trimming.part")
                tmp.unlink(missing_ok=True)
                args = ["-ss", f"{kf:.3f}", "-i", f, "-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero",
                        "-movflags", "+faststart", "-f", "mp4", str(tmp)]
                self.log(f"cutting off the used part: {os.path.basename(f)} (fresh from {fmt_time(kf)} stays)")
                try:
                    self._run(args, d - kf, "trim footage")
                    nd = media_duration(self.ffprobe, str(tmp))
                except Exception:
                    tmp.unlink(missing_ok=True)
                    raise
                if nd < (d - kf) * 0.95 - 2:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError("trimmed file is too short, original kept")
                same = os.path.normcase(os.path.abspath(str(final))) == os.path.normcase(os.path.abspath(f))
                gone_ok = retire(f)
                if gone_ok and (same or not final.exists()):
                    os.replace(str(tmp), str(final))          # fresh part under the footage's own name
                    out = final
                else:
                    # old file still open, or another file already has that name: keep a "[rest]" copy (never lost)
                    k = 1
                    out = Path(f).with_name(f"{stem} [rest].mp4")
                    while out.exists():
                        k += 1
                        out = Path(f).with_name(f"{stem} [rest {k}].mp4")
                    os.replace(str(tmp), str(out))
                    if not gone_ok:
                        self.log(f"old copy {os.path.basename(f)} is still open - it is never used again")
                self.log(f"fresh footage kept: {out.name} ({fmt_time(nd)}) in {os.path.basename(str(out.parent))}")
                self._dur_cache.pop(f, None)
                self._dur_cache.pop(str(out), None)
                if os.path.normcase(os.path.abspath(str(out))) != os.path.normcase(os.path.abspath(f)):
                    removed.append(f)
                new_order[0] = str(out)
        # new cursor: start of the (trimmed) list
        nk = lambda p_: os.path.normcase(os.path.abspath(p_))          # one path written two ways = the same file
        gone = {nk(x) for x in removed}
        inord = {nk(x) for x in new_order}
        new_order = [x for x in new_order if nk(x) not in gone]
        new_footage = new_order + [x for x in footage if nk(x) not in gone and nk(x) not in inord]
        allc = self.load_cursor()
        old_key = "|".join(sorted(os.path.abspath(x) for x in footage))
        allc.pop(old_key, None)
        new_key = "|".join(sorted(os.path.abspath(x) for x in new_footage))
        allc[new_key] = {"order": new_order + [x for x in new_footage if nk(x) not in {nk(y) for y in new_order}], "index": 0, "offset": keep_off,
                         "round": int(c.get("round", 0))}
        self.save_cursor(allc)
        self.write_records(new_footage, allc[new_key])    # the record follows the cut file (fresh from 0)
        return new_footage

    def next_scene_boundary(self, path: str, start: float, lookahead: float, thr: float) -> Optional[float]:
        """Time of the first shot change after `start` (within lookahead), or None."""
        cmd = [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", "-ss", f"{start:.3f}",
               "-t", f"{lookahead:.1f}", "-i", path,
               "-vf", f"scale=320:-2,select='gt(scene,{thr})',showinfo", "-an", "-f", "null", "-"]
        try:
            p = subprocess.run(cmd, timeout=600, **_popen_kwargs())
        except Exception:
            return None
        for line in (p.stderr or "").splitlines():
            m = re.search(r"pts_time:\s*([0-9.]+)", line)
            if m:
                return start + float(m.group(1))
        return None

    @staticmethod
    def footage_gap(audio_path: str) -> float:
        """Arjun's rule (19 Oct 2026): after each video 1-2 min more footage is cut off and thrown away (random, no
        scene search - fast), so the next video never starts on the last picture of this one.  Fixed per voice file
        -> the plan shown before rendering is exact."""
        import hashlib
        h = hashlib.sha1(os.path.basename(str(audio_path or "")).lower().encode("utf-8")).digest()
        return 60.0 + float(int.from_bytes(h[:4], "big") % 61)

    def cursor_skip(self, c: dict, secs: float) -> None:
        order, idx, off = c["order"], int(c["index"]), float(c["offset"])
        left = max(0.0, float(secs))
        while left > 0.0 and idx < len(order):
            f = order[idx]
            d = 12.0 if Path(f).suffix.lower() in IMAGE_EXT else self.duration(f)
            room = d - off
            if left < room - 1.0:
                off += left
                left = 0.0
            else:
                left -= max(0.0, room)
                idx, off = idx + 1, 0.0
        c["index"], c["offset"] = idx, round(off, 3)

    def advance_past_shot(self, c: dict, rs: RenderSettings, audio_path: str = "") -> None:
        """After a video: 1-2 min of footage after its end are cut off and thrown away (never used)."""
        gap = self.footage_gap(audio_path)
        self.cursor_skip(c, gap)
        self.log(f"footage: {gap:.0f} s after this video cut off and never used - the next video starts after it")

    def footage_plan(self, footage: list[str], c: dict, audio_lengths: list) -> dict:
        """What the next videos will use: for each voice (name, seconds) -> where its footage starts / ends, the
        10-60 s thrown away, and how much fresh footage is left after them.  Nothing is changed."""
        import copy
        c = copy.deepcopy(c)
        order = list(c.get("order") or sorted(footage))
        durs = [12.0 if Path(f).suffix.lower() in IMAGE_EXT else self.duration(f) for f in order]
        total = sum(durs)

        def pos(cc):
            i_, o_ = int(cc.get("index", 0)), float(cc.get("offset", 0.0))
            if i_ >= len(order):
                return total, "", 0.0
            return sum(durs[:i_]) + o_, os.path.basename(order[i_]), o_
        out = []
        for name, secs in audio_lengths:
            pb, fb, ob = pos(c)
            c_before = copy.deepcopy(c)
            gap = self.footage_gap(name)
            self.cursor_skip(c, gap)                  # thrown away first (1-2 min), then the video's footage
            p0, f0, o0 = pos(c)
            try:
                got = self.plan_unique(footage, float(secs), c, False, False, partial=True) if p0 < total - 0.5 else []
            except RuntimeError:
                got = []
            have = sum(float(g["length"]) for g in got)
            p1, f1, o1 = pos(c)
            ok = have >= float(secs) / 1.12 - 0.05
            if not ok:
                # not enough footage for THIS voice: it is skipped (uses no footage), the footage stays for the next
                # voices - a shorter one after it may still fit (exactly what the render does)
                c.clear(); c.update(c_before)
                short_by = max(0.0, float(secs) / 1.12 - (total - pb) + gap)
                out.append({"name": os.path.basename(str(name)), "voice": float(secs), "ok": False, "have": have,
                            "skip_from": pb, "gap": 0.0, "start": pb, "start_file": fb, "start_in_file": ob, "end": pb,
                            "next": pb, "next_file": fb, "next_in_file": ob, "short_by": short_by})
                continue
            out.append({"name": os.path.basename(str(name)), "voice": float(secs), "ok": ok, "have": have,
                        "skip_from": pb, "gap": gap,
                        "start": p0, "start_file": f0, "start_in_file": o0, "end": p1,
                        "next": p1, "next_file": f1, "next_in_file": o1})
        p, f_, o_ = pos(c)
        bad = [x for x in out if not x["ok"]]
        r = {"total": total, "items": out, "left": max(0.0, total - p), "next": p, "next_file": f_, "next_in_file": o_}
        if bad:
            r["short"] = max(x["short_by"] for x in bad)          # more footage needed for the biggest skipped voice
            r["skipped"] = len(bad)
        return r

    def render_unique(self, project: Project, segs: list[dict], audio_path: str, adur: float,
                      out_path: str, subtitle_file: Optional[str] = None, video_only: bool = False,
                      part_live: bool = False, effect_offset: float = 0.0):
        """Full render (video+audio) — or, with video_only, returns the ffmpeg args for a video-only render."""
        rs = project.render
        self._effect_offset = effect_offset
        W, H, F = rs.width, rs.height, rs.fps
        enc = pick_encoder(self.ffmpeg, rs.codec, rs.encoder)
        self.log(f"encoder: {enc}")
        args: list[str] = []
        filters: list[str] = []
        n = len(segs)
        tr = random.Random((self._video_seed or 0) ^ 0xF007)
        speed = 1.0
        if getattr(self, "_force_speed", None):
            speed = float(self._force_speed)
        elif rs.ft_speed:
            lim = 0.05 if rs.safe_mode else 0.1
            speed = round(tr.uniform(1 - lim, 1 + lim), 3)
            self.recipe["speed"] = f"{speed:.2f}x"
        xf = rs.ft_crossfade and n > 1 and rs.ft_crossfade_sec > 0
        D = float(rs.ft_crossfade_sec) if xf else 0.0
        gdev = self.gpu_device() if (self.gpu_render and self.fast_graph and
                                     (enc.endswith("_nvenc") or os.environ.get("AVM_GPU_ANY"))) else None
        # GPU render: the footage is decoded on the CPU (it has time now) - the graphics card is left to the
        # look + the encoder (measured: 12 % faster than CUDA decode next to the OpenCL work)
        hw = ["-hwaccel", "cuda"] if (enc.endswith("_nvenc") and self._cuda_decode_ok() and not gdev and
                                      not getattr(self, "_restyle", False)) else []
        # speed: the look's small 1-3 % reframe is done right here in the one scale every picture gets anyway
        # (before, it was a second full-size lanczos scale over every frame after the effects)
        self._reframe_in = self._reframe_params(project, W, H) if self.fast_graph else None
        if self._reframe_in:
            cw_, ch_, ox_, oy_, fl_ = self._reframe_in
            Wz, Hz = int(round(W * W / cw_ / 2)) * 2, int(round(H * H / ch_ / 2)) * 2
            if fl_:                                   # the picture is mirrored later -> the window is mirrored here
                ox_ = W - cw_ - ox_
            fit = (f"scale={Wz}:{Hz}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                   f"crop={W}:{H}:(iw-{Wz})/2+{ox_ * Wz / W:.2f}:(ih-{Hz})/2+{oy_ * Hz / H:.2f}")
        else:
            fit = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
        for i, s in enumerate(segs):
            length = s["length"] * speed  # source seconds needed
            if s["is_image"]:
                args += ["-loop", "1", "-framerate", str(F), "-t", f"{length:.3f}", "-i", s["path"]]
            else:
                # -reinit_filter 0: a video whose picture format changes in the middle (joined / exported files,
                # GPU decode falling back) must not rebuild the filters half way ("Error reinitializing filters")
                args += hw + ["-reinit_filter", "0", "-ss", f"{s['start']:.3f}", "-t", f"{length:.3f}", "-i", s["path"]]
            sp = f"setpts={1/speed:.5f}*PTS," if abs(speed - 1.0) > 1e-6 else ""
            # 1 Dec 2026: the speed change FIRST, then fps - so a slowed shot really gets more frames.  Before, fps came
            # first: the frame count stayed the source's, and the GPU render (which numbers the frames 1/fps apart)
            # made every part as long as the SOURCE (picture 40:20 instead of 44:18) -> every part made 3 times and
            # failed, since 23 Nov no video with "played x% slower" was finished (and 155 GB of tries filled C:)
            fr = f"fps={F}"
            if getattr(rs, "smooth_fps", False) and not s["is_image"]:   # Muse v8.0: 24/25/50 fps clips -> blend, no repeated frames
                src_fps = self._src_fps(s["path"]) / max(speed, 1e-6)
                if not any(abs(src_fps - F * m) < 0.05 * F for m in (1, 2)):
                    fr = f"framerate=fps={F}"
            filters.append(f"[{i}:v]{sp}{fr},{fit},"
                           f"setsar=1,format=yuv420p,setpts=PTS-STARTPTS[c{i}]")
        nat = bool(getattr(rs, "nat_on", False))
        cuts: list[tuple[float, float]] = []          # (local time of a shot change, light touch strength)

        def _cut_rng(seg):
            key = f'{os.path.basename(seg.get("path", ""))}|{round(float(seg.get("start", 0.0)), 1)}'.encode()
            return random.Random((self._video_seed or 0) ^ zlib.crc32(key))
        if n == 1:
            cur = "c0"
        elif xf:
            prev, off = "c0", segs[0]["length"] - D
            dips = 0
            for i in range(1, n):
                out = f"x{i}" if i < n - 1 else "cc"
                kind = "fade"
                if nat and getattr(rs, "nat_transitions", False):
                    cr = _cut_rng(segs[i])
                    u = cr.random()
                    if u < 0.10 and D >= 0.9:
                        kind, dips = "fadeblack", dips + 1          # short dip through black
                    elif u < 0.30:
                        cuts.append((off + D * 0.5, cr.uniform(0.025, 0.045)))   # soft light touch in the dissolve
                filters.append(f"[{prev}][c{i}]xfade=transition={kind}:duration={D:.3f}:offset={max(0.0, off):.3f}[{out}]")
                prev = out
                off += segs[i]["length"] - D
            cur = "cc"
            self.recipe["crossfade"] = f"{D:.1f}s" + (f" ({dips} dips, {len(cuts)} light touches)" if nat else "")
        else:
            filters.append("".join(f"[c{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[cc]")
            cur = "cc"
            if nat and getattr(rs, "nat_transitions", False):
                t_ = 0.0
                for i in range(1, n):
                    t_ += segs[i - 1]["length"]
                    cr = _cut_rng(segs[i])
                    if cr.random() < 0.15:
                        cuts.append((t_, cr.uniform(0.02, 0.035)))
        # slow Ken Burns zoom (sinusoidal, seamless)
        if rs.ft_zoom and rs.ft_zoom_pct > 0:
            z = min(rs.ft_zoom_pct, 6.0 if rs.safe_mode else 20.0) / 100.0
            per = max(10.0, float(rs.ft_zoom_period))
            ph = tr.uniform(0, 6.283)
            # scale up by (1+z*(0.5+0.5*sin)) then crop centre -> smooth breathing zoom
            to = float(effect_offset or 0.0)
            sw = f"trunc(iw*(1+{z:.4f}*(0.5+0.5*sin(2*PI*(t+{to:.3f})/{per:.2f}+{ph:.3f})))/2)*2"
            sh = f"trunc(ih*(1+{z:.4f}*(0.5+0.5*sin(2*PI*(t+{to:.3f})/{per:.2f}+{ph:.3f})))/2)*2"
            filters.append(f"[{cur}]scale=w='{sw}':h='{sh}':eval=frame,crop={W}:{H}:(iw-{W})/2:(ih-{H})/2,setsar=1[vz]")
            cur = "vz"
            self.recipe["zoom"] = f"{z*100:.0f}% / {per:.0f}s"
        if rs.ft_sharpen and rs.ft_sharpen > 0:
            a = min(1.0, rs.ft_sharpen) * (0.6 if rs.safe_mode else 1.5)
            filters.append(f"[{cur}]unsharp=5:5:{a:.2f}:5:5:0[vsh]")
            cur = "vsh"
        g0, gc0 = len(filters), cur
        self._gspec = [] if gdev else None
        if nat:
            total = float(getattr(self, "_nat_total", None) or 0.0)
            if not video_only or total <= 0:
                total = max(total, float(adur) + float(effect_offset or 0.0))
            cur = self._natural_touch(rs, filters, cur, W, H, F, cuts, float(effect_offset or 0.0), total)
        fi, fo = max(0.0, rs.ft_fade_in), max(0.0, rs.ft_fade_out)
        if video_only:                       # parallel part: fade in only on the first part, out only on the last
            if effect_offset > 0.001:
                fi = 0.0
            if not part_live:
                fo = 0.0
        if fi > 0 or fo > 0:
            fd = []
            if fi > 0:
                fd.append(f"fade=t=in:st=0:d={fi:.2f}")
            if fo > 0 and adur > fo + 1:
                fd.append(f"fade=t=out:st={adur - fo:.3f}:d={fo:.2f}")
            filters.append(f"[{cur}]{','.join(fd)}[vfd]")
            self._gs("fade", len(filters) - 1, len(filters), fi=fi, fi_st=0.0,
                     fo=fo if (fo > 0 and adur > fo + 1) else 0.0, fo_st=adur - fo)
            cur = "vfd"
        cur, idx = self._post_chain(project, args, filters, cur, n)
        self._reframe_in = None
        if self._gspec is not None:
            cur, idx = self._gpu_swap(project, args, filters, g0, gc0, cur, idx, W, H, F, gdev, float(adur))
        self._gspec = None
        cur, idx = self._hill_layers(args, filters, cur, idx, F, float(adur), float(effect_offset or 0.0))
        if subtitle_file:
            _fd = getattr(self, "sub_fontsdir", "") or ""          # 31 Dec 2026 (Muse): captions use the skill's fonts
            filters.append(f"[{cur}]subtitles='{_ff_escape_path(subtitle_file)}'"
                           + (f":fontsdir='{_ff_escape_path(_fd)}'" if _fd else "") + "[vs]")
            cur = "vs"
        if video_only:
            live = []
            if self.live_frame and effect_offset < 0.001:      # first part = the one that starts first -> live picture at once
                filters.append(f"[{cur}]split[vmain][vlive]")
                filters.append("[vlive]fps=1/2,scale=640:-2[vlf]")
                cur = "vmain"
                live = ["-map", "[vlf]", "-update", "1", "-q:v", "6", self.live_frame]
            fc = ";".join(filters)
            out_args = ["-map", f"[{cur}]", "-an", "-t", f"{adur:.3f}", "-r", str(F)] + \
                       encoder_args(enc, rs.quality, F) + ["-map_metadata", "-1", "-movflags", "+faststart", out_path] + live
            return args + ["-filter_complex", fc] + out_args
        args += ["-i", audio_path]
        aidx = idx
        amap, extra_in = self._audio_chain(project, filters, aidx, adur)
        args += extra_in
        live = []
        if self.live_frame:
            filters.append(f"[{cur}]split[vmain][vlive]")
            filters.append("[vlive]fps=1/2,scale=640:-2[vlf]")
            cur = "vmain"
            live = ["-map", "[vlf]", "-update", "1", "-q:v", "6", self.live_frame]
        fc = ";".join(filters)
        out_args = ["-map", f"[{cur}]", "-map", amap, "-t", f"{adur:.3f}", "-r", str(F)] + \
                   encoder_args(enc, rs.quality, F) + \
                   self._acodec(project, audio_path, amap) + \
                   ["-map_metadata", "-1", "-movflags", "+faststart", out_path] + live
        self.log(f"rendering {fmt_time(adur)} of unique footage ({n} piece(s))")
        self._run(args + ["-filter_complex", fc] + out_args, adur, "render")
        return None

    def _natural_touch(self, rs: "RenderSettings", filters: list[str], cur: str, W: int, H: int, F: int,
                       cuts: list, off: float, total: float) -> str:
        """Human touch on the footage (before colour + effects): hand-held camera, breathing light, cloud shadows,
        lens glow, mood moving over the whole video, fine grain.  Everything is subtle and different per video,
        and uses absolute time (t + part offset) so parallel parts join without a jump."""
        nseed = int(getattr(self, "_nat_seed", 0) or 0) or (self._video_seed or 0)    # 🔒 the channel's natural touch
        r = random.Random(nseed ^ 0x4A7E)
        self.recipe["nat_seed"] = nseed
        T = f"(t+{off:.3f})"
        notes = []
        # --- hand-held camera (sub-pixel: perspective warp, no 1-px steps)
        if getattr(rs, "nat_camera", False):
            A = W * r.uniform(0.0030, 0.0048)                 # ~6-9 px drift at 1080p
            rot = math.radians(r.uniform(0.08, 0.16))         # tiny sway
            ps = [r.uniform(9, 16), r.uniform(4.0, 7.0), r.uniform(1.7, 2.6)]
            ph = [r.uniform(0, 6.283) for _ in range(9)]
            Tn = f"(in/{F}+{off:.3f})"

            def wob(k):
                return (f"(0.62*sin(2*PI*{Tn}/{ps[0]:.3f}+{ph[3*k]:.3f})+0.28*sin(2*PI*{Tn}/{ps[1]:.3f}+{ph[3*k+1]:.3f})"
                        f"+0.10*sin(2*PI*{Tn}/{ps[2]:.3f}+{ph[3*k+2]:.3f}))")
            dx, dy, da = f"({A:.3f}*{wob(0)})", f"({A * 0.7:.3f}*{wob(1)})", f"({rot:.6f}*{wob(2)})"
            m = (A * 1.05 + rot * math.hypot(W, H) / 2) / min(W, H) + 0.004    # margin that hides every edge
            hw, hh = W / 2 * (1 - 2 * m), H / 2 * (1 - 2 * m)
            cx, cy = W / 2, H / 2

            def corner(sx, sy):
                vx, vy = sx * hw, sy * hh
                x = f"({cx:.2f}+{dx}+{vx:.2f}*cos({da})-({vy:.2f})*sin({da}))"
                y = f"({cy:.2f}+{dy}+{vx:.2f}*sin({da})+({vy:.2f})*cos({da}))"
                return x, y
            (x0, y0), (x1, y1), (x2, y2), (x3, y3) = corner(-1, -1), corner(1, -1), corner(-1, 1), corner(1, 1)
            filters.append(f"[{cur}]perspective=x0='{x0}':y0='{y0}':x1='{x1}':y1='{y1}':x2='{x2}':y2='{y2}':"
                           f"x3='{x3}':y3='{y3}':interpolation=linear:eval=frame[nhc]")
            self._gs("persp", len(filters) - 1, len(filters), x0=x0, y0=y0, x1=x1, y1=y1, x2=x2, y2=y2)
            cur = "nhc"
            notes.append("hand-held")
        # --- light: breathing exposure, passing cloud shadows, light touches at shot changes, mood over the video
        bri, gr, gb = [], [], []
        if getattr(rs, "nat_light", False):
            a1, p1 = r.uniform(0.006, 0.012), r.uniform(7, 14)
            bri.append(f"{a1:.4f}*sin(2*PI*{T}/{p1:.2f}+{r.uniform(0, 6.283):.3f})")
            if r.random() < 0.75:                              # a soft cloud shadow every ~40-90 s
                cp, ca = r.uniform(40, 90), r.uniform(0.02, 0.035)
                bri.append(f"-{ca:.4f}*pow(sin(PI*{T}/{cp:.2f}+{r.uniform(0, 3.14):.3f}),24)")
            notes.append("breathing light")
        for (ct, cs) in cuts[:40]:
            bri.append(f"{cs:.4f}*exp(-pow((t-{ct:.3f})/0.45,2))")
        if getattr(rs, "nat_day", False) and total > 120:
            mode = r.choice(["warm", "warm", "cool", "none"])
            if mode != "none":
                k = r.uniform(0.025, 0.045) * (1 if mode == "warm" else -1)
                p = f"min(1,max(0,{T}/{total:.2f}))"
                gr.append(f"1+{k:.4f}*{p}")
                gb.append(f"1-{k:.4f}*{p}")
                notes.append("towards evening" if mode == "warm" else "towards night")
        if bri or gr:
            eq = [f"brightness='{'+'.join(bri) or '0'}'"]
            if gr:
                eq += [f"gamma_r='{gr[0]}'", f"gamma_b='{gb[0]}'"]
            filters.append(f"[{cur}]eq={':'.join(eq)}:eval=frame[nlt]")
            self._gs("eq", len(filters) - 1, len(filters), bri="+".join(bri) or "0",
                     gr=gr[0] if gr else "", gb=gb[0] if gr else "")
            cur = "nlt"
        # --- lens glow (soft bloom on highlights), worked out at 1/4 size and blended on brightness only -> cheap
        if getattr(rs, "nat_glow", False):
            gop = r.uniform(0.10, 0.20)
            thr = r.randint(178, 200)
            w4, h4 = max(2, W // 4 // 2 * 2), max(2, H // 4 // 2 * 2)
            sig = r.uniform(4, 7)
            gi0 = len(filters)
            filters.append(f"[{cur}]split[nga][ngb]")
            if self.fast_graph:
                # speed: the glow is grey only -> made and blended on the brightness plane alone (screen as a
                # 256x256 table), the colour planes are passed through untouched.  Same picture.
                filters.append(f"[ngb]scale={w4}:{h4}:flags=fast_bilinear,format=gray,lut=y='clip((val-{thr})*3,0,255)',"
                               f"gblur=sigma={sig:.1f},scale={W}:{H}:flags=fast_bilinear[ngl]")
                filters.append("[nga]format=yuv420p,extractplanes=y+u+v[ngy][ngu][ngv]")
                filters.append(f"[ngy][ngl]lut2=c0='x+{gop:.3f}*(y*(255-x)/255)'[ngy2]")
                filters.append("[ngy2][ngu][ngv]mergeplanes=0x001020:yuv420p[ngo]")
            else:
                filters.append(f"[ngb]scale={w4}:{h4}:flags=fast_bilinear,lutyuv=y='clip((val-{thr})*3,0,255)':u=128:v=128,"
                               f"gblur=sigma={sig:.1f},scale={W}:{H}:flags=fast_bilinear[ngl]")
                filters.append(f"[nga][ngl]blend=c0_mode=screen:c0_opacity={gop:.3f}:c1_mode=normal:c1_opacity=1:"
                               f"c2_mode=normal:c2_opacity=1,format=yuv420p[ngo]")   # colour planes: keep the picture's own colour (opacity 0 took the grey glow layer's colour -> black & white video)
            self._gs("glow", gi0, len(filters), thr=thr, sig=sig, gop=gop, w4=w4, h4=h4)
            cur = "ngo"
            notes.append(f"lens glow {gop*100:.0f}%")
        # --- fine grain, own seed per video
        if getattr(rs, "nat_grain", False):
            g = r.randint(3, 5)
            nsd = r.randint(1, 99999)
            filters.append(f"[{cur}]noise=alls={g}:allf=t:all_seed={nsd}[ngr]")
            self._gs("noise", len(filters) - 1, len(filters), g=g, seed=nsd)
            cur = "ngr"
            notes.append("fine grain")
        if notes:
            self.recipe["natural"] = ", ".join(notes)
            self.log("natural touch: " + ", ".join(notes))
        return cur

    # ---- parallel parts: split the timeline into windows, render video-only in parallel, concat, mux audio
    def _plan_chapters(self, segs: list[dict], adur: float, minutes: float) -> list[tuple]:
        """Chapter borders about every `minutes`, moved onto the nearest shot change (the change is invisible)."""
        r = random.Random((self._video_seed or 0) ^ 0xC8A9)
        L = minutes * 60.0
        # where each footage piece sits on the video timeline
        spans, pos = [], 0.0
        for sg in segs:
            spans.append((pos, pos + sg["length"], sg))
            pos += sg["length"]
        borders, t = [0.0], 0.0
        while True:
            t = borders[-1] + L * r.uniform(0.85, 1.2)
            if t > adur - L * 0.5:
                break
            best = t
            for a, b, sg in spans:
                if a <= t < b and not sg.get("is_image"):
                    ft = sg["start"] + (t - a)
                    lo, hi = max(sg["start"], ft - 25), min(sg["start"] + sg["length"], ft + 25)
                    try:
                        cuts = [c for c in self.detect_cuts(sg["path"], lo, hi) if lo + 0.5 < c < hi - 0.5]
                    except Cancelled:
                        raise
                    except Exception:
                        cuts = []
                    if cuts:
                        c = min(cuts, key=lambda x: abs(x - ft))
                        best = a + (c - sg["start"])
                    break
                if a <= t < b:
                    break
            if best - borders[-1] < 30:
                best = t
            borders.append(round(best, 3))
        borders.append(adur)
        return [(borders[i], borders[i + 1], r.randrange(1, 1 << 30)) for i in range(len(borders) - 1)]

    def _split_segs(self, segs: list[dict], t0: float, t1: float) -> list[dict]:
        out, pos = [], 0.0
        for s in segs:
            a, b = pos, pos + s["length"]
            lo, hi = max(a, t0), min(b, t1)
            if hi - lo > 0.01:
                sp = float(getattr(self, "_force_speed", None) or 1.0)     # source seconds per output second
                out.append({**s, "start": s["start"] + (lo - a) * sp, "length": hi - lo})
            pos = b
            if pos >= t1:
                break
        return out

    def _dissolve_groups(self, pieces: list[dict], adur: float, parts: int, D: float) -> list[tuple]:
        """Split dissolving shots into parallel parts.  A part ends right after a dissolve into shot k is complete;
        the next part starts with shot k (without its first D seconds, they were shown in the dissolve)."""
        starts, t = [], 0.0
        for i, p in enumerate(pieces):
            starts.append(t)
            t += p["length"] - D
        L = adur / max(1, parts)
        groups = []
        k, k_trim, g_t0 = 0, 0.0, 0.0
        n = len(pieces)
        while k < n:
            target = g_t0 + L
            m = k
            while m + 1 < n and starts[m + 1] + D < target:
                m += 1
            if m + 1 >= n or len(groups) == parts - 1:
                sub = [dict(p) for p in pieces[k:]]
                sub[0]["start"] += k_trim
                sub[0]["length"] -= k_trim
                groups.append((sub, g_t0, adur - g_t0))
                break
            # this part: shots k..m, plus the first D seconds of shot m+1 (the dissolve)
            sub = [dict(p) for p in pieces[k:m + 2]]
            sub[0]["start"] += k_trim
            sub[0]["length"] -= k_trim
            sub[-1]["length"] = D + 0.001
            dur = sum(p["length"] for p in sub) - D * (len(sub) - 1)
            groups.append((sub, g_t0, dur))
            g_t0 += dur
            k, k_trim = m + 1, D
        return groups

    def render_unique_parallel(self, project: Project, segs: list[dict], audio_path: str, adur: float,
                               out_path: str, parts: int, subtitle_file: Optional[str] = None,
                               dissolve: float = 0.0, chapters: Optional[list] = None,
                               bounds: Optional[list] = None) -> None:
        rs = project.render
        self._nat_total = adur
        workdir, own = self._work_dir("parts")
        try:
            jobs = []
            if chapters:
                # each chapter = its own colour + effects; it starts exactly at a shot change -> no visible jump
                self._chapter_seeds = [cs for _a, _b, cs in chapters]
                try:
                    for i, (t0, t1, cs) in enumerate(chapters):
                        sub = self._split_segs(segs, t0, t1)
                        if not sub:
                            continue
                        self._chapter_seed = cs
                        self.log(f"chapter {i + 1}/{len(chapters)}: {fmt_time(t0)} - {fmt_time(t1)}")
                        pf = os.path.join(workdir, f"part{i:03d}.mp4")
                        a = self.render_unique(project, sub, audio_path, t1 - t0, pf, subtitle_file=None,
                                               video_only=True, part_live=(i == len(chapters) - 1), effect_offset=t0)
                        jobs.append((len(jobs), pf, t1 - t0, a))
                finally:
                    self._chapter_seed = None
            elif dissolve > 0 and len(segs) > 1:
                groups = self._dissolve_groups(segs, adur, parts, dissolve)
                for i, (sub, t0, dur) in enumerate(groups):
                    pf = os.path.join(workdir, f"part{i:02d}.mp4")
                    a = self.render_unique(project, sub, audio_path, dur, pf, subtitle_file=None, video_only=True,
                                           part_live=(i == len(groups) - 1), effect_offset=t0)
                    jobs.append((i, pf, dur, a))
            else:
                if bounds:                        # old video cut at keyframes: the parts are exactly its pieces
                    parts = len(bounds) - 1
                else:
                    bounds = [adur * i / parts for i in range(parts + 1)]
                for i in range(parts):
                    t0, t1 = bounds[i], bounds[i + 1]
                    sub = self._split_segs(segs, t0, t1)
                    if not sub:
                        continue
                    pf = os.path.join(workdir, f"part{i:02d}.mp4")
                    a = self.render_unique(project, sub, audio_path, t1 - t0, pf, subtitle_file=None,
                                           video_only=True, part_live=(i == parts - 1), effect_offset=t0)
                    jobs.append((i, pf, t1 - t0, a))
            self._effect_offset = 0.0
            acc, self._part_joins = 0.0, []
            for _j in jobs[:-1]:
                acc += _j[2]
                self._part_joins.append(round(acc, 3))
            workers = max(1, min(len(jobs), parts))
            # Full speed: the RTX encoder has 2 NVENC chips - more than 3 parts at once is NOT faster, it only
            # heats the CPU (6 parts = 6 decoders + 6 filter graphs on the CPU -> 100 C on the 14700K).
            if not getattr(self, "light_mode", False) and workers > 3:
                workers = 3
                self.log("full speed: 3 parts at a time (more is not faster with the GPU encoder, only hotter)")
            if getattr(self, "light_mode", False):      # Light mode: PC stays free for other work (about half the load)
                workers = max(1, min(2, workers))
                self.log(f"light mode: {workers} part(s) at a time, half the threads, low priority")
            others = share.busy(0) if share else []
            self._others_busy = bool(others)
            if others:
                # other heavy video work (Filmora export / Caption Maker / Video Maker) -> give way properly
                workers = 1 if getattr(self, "light_mode", False) else max(1, min(2, workers))
                self.log("smart share: " + ", ".join(others) + f" is running -> {workers} part(s) at a time, half the threads")
            self.log(f"rendering {fmt_time(adur)} in {len(jobs)} parts, {workers} at a time")
            try:                                  # old live picture (last video) away -> never show a stale frame
                if self.live_frame and os.path.exists(self.live_frame):
                    os.remove(self.live_frame)
            except OSError:
                pass
            self.check_disk(project, adur, workdir, out_path)       # 1 Dec 2026: room for the parts + the video first
            gate = threading.Semaphore(workers)
            progress = [0.0] * len(jobs)
            errors: list[str] = []
            procs = []
            tot = share.threads_total() if share else (os.cpu_count() or 4)
            if getattr(self, "light_mode", False):
                tot = max(2, tot // 2)
            if others:                            # another heavy app is working -> half of what is left
                tot = max(2, tot // 2)
            nthr = str(max(2, tot // workers))
            try:                                  # the exact part commands -> Speed test replays them (render profile)
                _cd = self.app_dir / "cache"
                _cd.mkdir(parents=True, exist_ok=True)
                with open(_cd / "last_parts.json", "w", encoding="utf-8") as _fh:
                    json.dump({"nthr": nthr, "workers": workers, "jobs": [{"dur": j[2], "args": j[3]} for j in jobs]},
                              _fh, ensure_ascii=False)
            except Exception:
                pass

            def _sig(a):
                import hashlib
                return hashlib.sha1(json.dumps(a, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

            def _part_ok(pf, dur, a):
                """a part made before (the same job broke / was stopped later) - used again when nothing changed"""
                mk = pf + ".done"
                try:
                    if not (os.path.isfile(pf) and os.path.isfile(mk)):
                        return False
                    if open(mk, encoding="utf-8").read().strip() != _sig(a):
                        return False
                    bad = self.part_problem(pf, dur)
                    if bad:
                        self.log(f"resume: {os.path.basename(pf)} is spoiled ({bad}) - it is made again")
                        try:
                            os.replace(mk, mk + ".bad")
                        except OSError:
                            pass
                        return False
                    return True
                except Exception:
                    return False

            reused = [j for j in jobs if not own and _part_ok(j[1], j[2], j[3])]
            if reused:
                self.log(f"resume: {len(reused)} of {len(jobs)} parts were made before - used again")

            def run_part(k, pf, dur, a):
                if any(j[0] == k for j in reused):
                    progress[k] = 1.0
                    return
                with gate:
                    _caption_turn(self.log, self._stop.is_set)     # 15 Dec 2026: captions first, then this part
                    if not self._stop.is_set():
                        _run_part(k, pf, dur, a)
                        if progress[k] >= 1.0 and not own:
                            try:
                                with open(pf + ".done", "w", encoding="utf-8") as fh:
                                    fh.write(_sig(a))
                            except OSError:
                                pass

            def _run_part(k, pf, dur, a, attempt=1):
                # each run writes its own file (part03.r<pid>_<try>.mp4) and moves it to part03.mp4 only when it is
                # complete and checked -> nothing else (an ffmpeg left from before) can ever write into a part
                a_orig = a
                tmp = pf[:-4] + f".r{os.getpid()}_{attempt}.mp4"
                a = [tmp if x_ == pf else x_ for x_ in a]
                cmd = [self.ffmpeg, "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-stats_period", "0.5",
                       "-progress", "pipe:1", "-filter_threads", nthr, "-filter_complex_threads", nthr, "-threads", nthr] + a
                kw = _popen_kwargs()
                if os.name == "nt" and (self.low_priority or getattr(self, "light_mode", False) or (share and share.flags())):
                    kw["creationflags"] = kw.get("creationflags", 0) | 0x00004000
                pr = subprocess.Popen(self._fit_cmd(cmd), **kw)
                if share:
                    share.started(pr.pid)
                procs.append(pr)
                tail: list[str] = []

                def rd():
                    try:
                        for line in pr.stderr:  # type: ignore
                            if line.strip():
                                tail.append(line.strip())
                                del tail[:-30]
                    except Exception:
                        pass
                threading.Thread(target=rd, daemon=True).start()
                seen = {"t": time.time(), "stalled": False}

                def watch():
                    """a part that stops moving (ffmpeg hung - GPU / driver / starved) is stopped and made again"""
                    n_ = 0
                    while pr.poll() is None:
                        time.sleep(5)
                        n_ += 1
                        if n_ % 6 == 0 and disk_free(workdir) < self.DISK_STOP:      # 1 Dec 2026: never fill the drive
                            if not any("disk" in e_ for e_ in errors):
                                errors.append(f"part {k+1}: the drive of {workdir[:3]} is almost full "
                                              f"({disk_free(workdir) / 1e9:.1f} GB free) - stopped before it is full")
                            pass
                            try:
                                pr.kill()
                            except Exception:
                                pass
                            return
                        if time.time() - seen["t"] > self.STALL_S and pr.poll() is None and not self._stop.is_set():
                            seen["stalled"] = True
                            self.log(f"part {k + 1}: no progress for {int(self.STALL_S)} s - stopping it and making it again"
                                     + (" (ffmpeg: " + " | ".join(tail[-3:])[:300] + ")" if tail else ""))
                            try:
                                pr.kill()
                            except Exception:
                                pass
                            return
                threading.Thread(target=watch, daemon=True).start()
                try:
                    for line in pr.stdout:  # type: ignore
                        if self._stop.is_set():
                            pr.kill()
                            return
                        line = line.strip()
                        if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                            try:
                                v = min(1.0, int(line.split("=", 1)[1]) / 1_000_000.0 / max(0.1, dur))
                                if v > progress[k] + 1e-6:
                                    seen["t"] = time.time()
                                progress[k] = v
                            except ValueError:
                                pass
                        elif line == "progress=end":
                            seen["t"] = time.time()          # finishing the file - the clock starts again
                finally:
                    rc = pr.wait()
                    if share:
                        share.ended(pr.pid)
                def _drop_tmp():
                    # 1 Dec 2026: a try that is not used is deleted at once (before, every failed try - 3.5 GB each -
                    # stayed in cache\jobs: 155 GB, C: full, the whole PC froze)
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                if seen["stalled"] and not self._stop.is_set():
                    _drop_tmp()
                    if attempt < 3:
                        progress[k] = 0.0
                        return _run_part(k, pf, dur, a_orig, attempt + 1)
                    errors.append(f"part {k+1}: stopped moving 3 times (GPU / driver busy?)")
                    return
                if self._stop.is_set():
                    _drop_tmp()
                    return
                if rc != 0:
                    _drop_tmp()
                    errors.append(f"part {k+1}: " + "\n".join(tail[-6:]))
                    return
                bad = self.part_problem(tmp, dur)
                if bad:
                    _drop_tmp()
                    if attempt < 3:
                        self.log(f"part {k + 1}: {bad} - making it again")
                        progress[k] = 0.0
                        return _run_part(k, pf, dur, a_orig, attempt + 1)
                    errors.append(f"part {k+1}: {bad}")
                    return
                try:
                    os.replace(tmp, pf)
                except OSError as e:
                    errors.append(f"part {k+1}: could not save it ({e})")
                    return
                progress[k] = 1.0
                self.log(f"part {k + 1} of {len(jobs)} made")

            threads = [threading.Thread(target=run_part, args=j, daemon=True) for j in jobs]
            t_start = time.time()
            meter = EtaMeter(adur)
            fclock = FinishClock(self.app_dir)
            f_busy = bool(getattr(self, "_others_busy", False))   # Filmora / other video work running (smart share)
            tail = fclock.predict(adur, f_busy)          # joining + sound + check, still to come after the parts
            for t in threads:
                t.start()
            while any(t.is_alive() for t in threads):
                time.sleep(0.5)
                frac = sum(p_ * j_[2] for p_, j_ in zip(progress, jobs)) / max(0.001, sum(j_[2] for j_ in jobs))
                self.live = meter.update(min(0.999, frac))
                # for the hub's Home card: "part 14 / 28 · 13 parts from before used again"
                self.live.update(part=sum(1 for p_ in progress if p_ >= 1.0), parts=len(jobs), reused=len(reused), t0=t_start)
                if self.live.get("eta") is not None:
                    self.live["render_eta"] = self.live["eta"]
                    self.live["eta"] = round(self.live["eta"] + tail, 1)        # 'Time left' = parts + joining + sound
                    self.live["finish_at"] = round(time.time() + self.live["eta"], 1)
                    self.live["tail"] = round(tail, 1)
                eta = self.live["eta"]
                self.progress("render", min(0.98, frac), fmt_time(eta) if eta else "")
                if self._stop.is_set():
                    for pr in procs:
                        try:
                            pr.kill()
                        except Exception:
                            pass
            for t in threads:
                t.join()
            if self._stop.is_set():
                raise Cancelled()
            if errors:
                raise RuntimeError("parallel render failed:\n" + "\n".join(errors))
            for _i, pf, _d, _a in jobs:
                if not os.path.isfile(pf):
                    raise RuntimeError(f"parallel render failed: part {_i + 1} is missing")
            t_join = time.time()
            self.live = {"finishing": 1, "done": 0.0, "total": round(adur, 1), "elapsed": 0.0, "speed": 0, "t0": t_join,
                         "eta": round(tail, 1), "finish_at": round(t_join + tail, 1)}
            self._fin_t0, self._fin_end = t_join, t_join + tail
            self.progress("join", 0.0, fmt_time(tail))
            self.log("all parts made - now joining them and making the sound (a long video takes a few minutes, "
                     f"about {fmt_time(tail)})")
            # concat parts (stream copy) + audio
            lst = os.path.join(workdir, "parts.txt")
            with open(lst, "w", encoding="utf-8") as f:
                for _i, pf, _d, _a in jobs:
                    f.write("file '" + pf.replace("\\", "/").replace("'", "'\\''") + "'\n")
            filters: list[str] = []
            amap, extra_in = self._audio_chain(project, filters, 1, adur)
            args = ["-f", "concat", "-safe", "0", "-i", lst, "-i", audio_path] + extra_in
            if filters:
                args += ["-filter_complex", ";".join(filters)]
            args += ["-map", "0:v:0", "-map", amap, "-t", f"{adur:.3f}", "-c:v", "copy"] + \
                self._acodec(project, audio_path, amap) + ["-movflags", "+faststart",
                     "-video_track_timescale", "90000", out_path]
            self._run(args, adur, "final", eta_add=FinishClock.QC_S)
            fclock.record(adur, time.time() - t_join, f_busy)            # this PC's real joining time, for the next ones
        finally:
            if own:
                shutil.rmtree(workdir, ignore_errors=True)

    def _work_dir(self, sub: str):
        """-> (folder, own).  A job folder from the queue (kept after a break so the job can resume, removed by the
        queue when done) or a temp folder of its own (removed right away)."""
        jd = getattr(self, "job_dir", None)
        if jd:
            d = os.path.join(jd, sub)
            os.makedirs(d, exist_ok=True)
            return d, False
        return tempfile.mkdtemp(prefix=f"aavm_{sub}_"), True

    def timeline(self, out_path: str, dur: float = 0.0) -> dict:
        """What is where in the finished video (for the Timeline view): clips with their place in the video and in
        their own file, the joins, and the look on top.  Built from the plan the render used - no extra work."""
        tl = getattr(self, "_tl", None) or {}
        segs, D = tl.get("segs") or [], float(tl.get("D") or 0.0)
        if not dur:
            try:
                dur = media_duration(self.ffprobe, out_path)
            except Exception:
                dur = sum(float(x.get("length", 0)) for x in segs)
        clips, joins = [], []

        def place(seq, t, rep=0):
            for i, sg in enumerate(seq):
                ln = float(sg.get("length") or 0)
                if ln <= 0:
                    continue
                t1 = min(dur, t + ln)
                clips.append({"t0": round(t, 3), "t1": round(t1, 3), "file": sg.get("path", ""),
                              "name": os.path.basename(sg.get("path", "")), "in": round(float(sg.get("start") or 0), 3),
                              "out": round(float(sg.get("start") or 0) + ln, 3), "image": bool(sg.get("is_image")),
                              "rep": rep})
                t = t + ln - D
                if t < dur - 0.05:
                    joins.append(round(t, 3))
                if t >= dur:
                    break
            return t

        if tl.get("mode") == "loop" and segs and tl.get("loop_len"):
            L, r = float(tl["loop_len"]), 0
            while r * L < dur and r < 400:
                place(segs[:-1] if len(segs) > 1 else segs, r * L, r)
                r += 1
            clips[:] = [c for c in clips if c["t0"] < dur]
        else:
            place(segs, 0.0)
        joins = sorted(set(j for j in joins if 0 < j < dur))
        rec = dict(getattr(self, "recipe", {}) or {})
        keep = ("colour", "colours", "filter", "look", "effects", "darken", "frame", "music", "tint", "old_film",
                "transitions", "chapters", "footage_speed", "speed", "zoom", "crossfade", "natural", "logos", "mode", "fx_used",
                "look_used", "nat_seed")
        return {"video": out_path, "dur": round(dur, 3), "mode": tl.get("mode", ""), "dissolve": D,
                "loop_len": tl.get("loop_len"), "clips": clips[:3000], "joins": joins[:3000],
                "files": sorted({c["name"] for c in clips}), "look": {k: rec[k] for k in keep if k in rec},
                "made": time.strftime("%Y-%m-%d %H:%M")}

    def qc_frames(self, out_path: str, segs: Optional[list] = None) -> None:
        """a frame at the start, at the joins / cuts, and at the end + recipe json, in _qc\\<name>\\"""
        try:
            d = media_duration(self.ffprobe, out_path)
            qd = Path(out_path).parent / "_qc" / Path(out_path).stem
            qd.mkdir(parents=True, exist_ok=True)
            pts = [1.0] + [p_ + 1.2 for p_ in self.qc_points(d, extra=6)[:-1]] + [max(0.0, d - 1.5)]
            pts = sorted(set(round(min(p_, max(0.0, d - 1.5)), 1) for p_ in pts))[:12]
            for i, t in enumerate(pts):
                subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", out_path,
                                "-frames:v", "1", "-vf", "scale=960:-2", "-q:v", "4", str(qd / f"{i+1}_{fmt_time(t).replace(':', '-')}.jpg")],
                               timeout=60, **_popen_kwargs())
            rec = {"output": out_path, "length": fmt_time(d), "recipe": self.recipe,
                   "footage": [{"file": os.path.basename(x["path"]), "from": fmt_time(x["start"]), "length": fmt_time(x["length"])} for x in (segs or [])],
                   "made": time.strftime("%Y-%m-%d %H:%M:%S")}
            (qd / "recipe.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
            self.log(f"QC frames saved: {qd}")
        except Exception as e:
            self.log(f"QC frames failed: {e}")

    # ---- one video
    def make_video(self, project: Project, audio_path: str, out_path: str, seed: Optional[int] = None,
                   loop_cache: Optional[dict] = None, subtitle_file: Optional[str] = None) -> str:
        self._remember_lib = True
        self._nat_seed = int(getattr(project, "lib_nat_lock", 0) or 0)
        self._part_joins = []
        self._recipe_has_ovl = False
        self._music_hold = None
        self._tl = None
        self._voice_path = audio_path or ""
        self._bed_files = []
        self.last_picks = []
        self.music_pick = None
        try:
            res = self._make_video(project, audio_path, out_path, seed, loop_cache, subtitle_file)
            try:                             # what this video used - for ⟲ Again (keep the same colour / effects)
                ss = self._seed_set()
                self.last_picks = [[k[0], k[1], v] for k, v in self._lib_pick.items()
                                   if k[1] in ss and v and k[0] in ("look", "look2", "recipe", "mix", "author", "fx")]
                ids = []
                for kd, _sd, v in self.last_picks:
                    if kd == "fx":
                        ids += v if isinstance(v, list) else [v]
                if ids:
                    self.recipe["fx_used"] = [{"id": x, "name": self.fx_name(x)} for x in dict.fromkeys(ids)]
                lks = [v for kd, _sd, v in self.last_picks if kd in ("look", "look2") and isinstance(v, str)]
                if lks:                      # colours it used -> the colour pill can be used again / starred / locked
                    import looklib
                    have = {x["id"] for x in looklib.looks()}
                    lu = [{"id": x, "name": looklib.name_of(x)} for x in dict.fromkeys(lks) if x in have]
                    lu += [{"id": x, "name": self.recipe.get("colour") or x[4:]} for x in dict.fromkeys(lks) if x.startswith("lut:")]
                    if lu:
                        self.recipe["look_used"] = lu
            except Exception as e:
                self.log(f"used effects not saved: {e}")
            self._lib_commit()               # finished -> this channel never uses these effects / colour again
            self._marks_commit()             # and other channels using the same footage pick other colours / effects
            self._music_commit()             # and the next video starts with the next / an unused music track
            return res
        finally:
            self._hill_spec = None
            self._hill_caps = None
            self.cm_ass = None
            self._music_release()
            self._remember_lib = False
            self.keep_picks = None
            self.keep_music = None
            self.force_fx = None
            self.force_look = None
            self.force_music = None
            for f_ in getattr(self, "_bed_files", []) or []:        # this video's music bed: not needed any more
                try:
                    os.remove(f_)
                except OSError:
                    pass
            self._bed_files = []

    # ---- finished video in the queue: keep its picture order, length and own sound - add only the channel's look
    def _restyle_video(self, project: Project, video: str, out_path: str) -> str:
        """The video itself is the footage, played once from start to end (nothing cut, nothing reordered), and its
        own sound (voice, music, everything) is the sound of the new video - copied untouched when possible.
        On top: this channel's colour, effects, logos / moving watermark and frame."""
        self._step("footage")
        dur = media_duration(self.ffprobe, video)
        if dur <= 0:
            raise RuntimeError("Could not read the video length: " + video)
        tmp = Project.from_json(project.to_json())
        rs = tmp.render
        tmp.footage_files, tmp.footage_folder = [video], ""
        rs.mode = "unique"
        rs.allow_footage_repeat = True
        rs.flip_random = False           # a mirrored video would turn any text in it backwards
        rs.crop_random = 0
        rs.ft_speed = False
        rs.ft_crossfade = False
        rs.ft_zoom = False
        rs.motion = "none"
        rs.look_change_min = 0
        rs.trim_used_footage = False
        rs.move_used_footage = False      # restyle: the finished video itself is the "footage" - never moved
        rs.footage_sound = False         # the video's sound IS the main sound (not a quiet bed)
        rs.nat_camera = bool(getattr(rs, "restyle_motion", False))
        tmp.music.enabled = bool(getattr(rs, "restyle_music", False)) and tmp.music.enabled
        if not getattr(rs, "restyle_logos", True):
            tmp.overlays = []
        self._logo_tag = self._logo_tag_of(tmp)
        if not getattr(rs, "restyle_frame", True):
            tmp.frame.enabled = False
        if not getattr(rs, "restyle_darken", False):
            rs.dim_pct = 0.0
            rs.dim_auto = False                  # a finished video is only darkened when that is ticked
            rs.black_layer = 0.0
        if not getattr(rs, "restyle_colour", True):   # logo only / frame only: the picture itself stays as it is
            rs.look_random = False
            rs.color_grade = "none"
            rs.nat_on = False
            tmp.filters = []
            rs.grain = 0
            rs.vignette = 0
            rs.ft_sharpen = 0
            rs.black_layer = 0.0
            rs.edge_dark = 0.0
            self.log("colour OFF - the picture stays exactly as it is")
        self._match_source(tmp, [video])
        # sound: the video's own; a video without sound gets silence of the same length
        audio = video
        try:
            r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                "-of", "csv=p=0", video], **_popen_kwargs())
            if not (r.stdout or "").strip():
                sil = self.app_dir / "cache" / f"silence_v{int(dur) + 1}.wav"
                if not sil.exists():
                    sil.parent.mkdir(exist_ok=True)
                    subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                                    "anullsrc=r=48000:cl=stereo", "-t", f"{dur + 1:.2f}", str(sil)], **_popen_kwargs())
                audio = str(sil)
                self.log("the video has no sound - the new video is silent too")
        except Exception:
            pass
        plain = (not getattr(rs, "restyle_colour", True)) and not getattr(rs, "effects_on", True) and not tmp.overlays \
            and not tmp.frame.enabled and not rs.nat_camera and not rs.dim_pct and not rs.dim_auto and not self._author_on(tmp) \
            and getattr(self, "_cm_restyle", None) is None       # captions to burn: the picture is rendered, not copied
        if plain and audio == video and tmp.music.enabled and tmp.music.folder:
            # MUSIC ONLY page: the picture is copied as it is (no re-render, minutes not hours) + the music bed
            # repeated to the video's length and mixed under the video's own sound
            self.log(f"music only: {os.path.basename(video)} ({fmt_time(dur)}) - picture copied as it is, "
                     f"background music added under its sound")
            self.recipe["mode"] = "finished video + music only"
            self._video_dur = dur
            self._audio_segs = None
            self._tl = {"mode": "finished video", "segs": [{"path": video, "start": 0.0, "length": dur, "is_image": False}], "D": 0.0}
            filters: list[str] = []
            amap, extra = self._audio_chain(tmp, filters, 0, dur)
            args = ["-i", video] + extra
            if filters:
                args += ["-filter_complex", ";".join(filters)]
            args += ["-map", "0:v:0", "-map", amap, "-t", f"{dur:.3f}", "-c:v", "copy"] + \
                    self._acodec(tmp, video, amap) + ["-map_metadata", "-1", "-movflags", "+faststart", out_path]
            self._step("finish")
            self._run(args, dur, "final")
            self.verify_output(out_path, dur)
            if getattr(rs, "thumbnail", True):
                self.best_thumbnail(out_path, dur)
            return out_path
        self.log(f"finished video in: {os.path.basename(video)} ({fmt_time(dur)}) - its own picture order and sound "
                 f"stay, only colour / effects / logos / frame are added")
        self._hill_prepare(tmp, video, dur)
        cmr = getattr(self, "_cm_restyle", None)
        if cmr is not None:
            if self._hill_caps is None:
                self._hill_caps = cmr
                self.recipe["captions"] = "Caption Maker (inside the render)"
                self.recipe_cm = f"Caption Maker captions inside the look render ({len(cmr.items)} lines, one encode)"
                self.log(self.recipe_cm)
            else:
                self.log("this video has its own .srt captions (Hill captions folder) - those are used; "
                         "the Caption Maker captions are not added a second time")
            self.cm_burned = True
        self._author_prepare(tmp, video, dur)
        self._video_dur = dur
        pic = self._fix_timestamps(video, dur)    # the picture (sound is still taken from the video itself)
        segs = [{"path": pic, "start": 0.0, "length": dur, "is_image": False}]
        self._tl = {"mode": "finished video", "segs": [dict(x) for x in segs], "D": 0.0}
        self._seg0 = (video, 0.0)
        self._audio_segs = None
        self.recipe["mode"] = "finished video + look"
        self._restyle = True             # CPU decode for these (exported files often change format inside -> CUDA decode
        #                                  broke); the look itself runs on the GPU like a new video (22 Oct 2026)
        self.recipe["footage"] = [os.path.basename(video)]
        parts = rs.parallel_parts if rs.parallel_parts > 0 else max(1, min(6, (os.cpu_count() or 4) // 2))
        parts = int(min(parts, max(1, dur // (max(1.0, rs.part_minutes) * 60))))
        bounds = None
        if parts > 1:
            # The parts never seek into the long exported file: it is cut ONCE at keyframes (stream copy, no
            # re-encode) and every part starts at 0 of its own piece - exactly like part 1, which always worked.
            # (131.mp4, 22 Oct 2026: parts 2-6 opened with -ss never gave a frame, on CPU and GPU alike.)
            self._space_for_copy(project, pic, dur, out_path)   # 15 Dec 2026: before the copy, not after it
            psegs, bounds = self._cut_source(pic, dur, parts, rs)
            # 16 Dec 2026 (hay's mind 2: its picture ends 2.8 s before its voice -> it fell back to ONE slow piece,
            # 16 min instead of 8): a picture up to 5 s shorter than the voice still renders in parts
            if psegs and bounds and len(bounds) > 2 and abs(bounds[-1] - dur) < 5.0:
                segs, parts = psegs, len(bounds) - 1
            else:
                bounds, parts = None, 1

        def _render_all():
            if parts > 1:
                self.render_unique_parallel(tmp, segs, audio, dur, out_path, parts, None, bounds=bounds)
            else:
                self.render_unique(tmp, segs, audio, dur, out_path, None)
        _render_all()                         # no automatic CPU (Arjun, 23 Oct): an error stops the video with its reason
        self._step("finish")
        self.verify_output(out_path, dur)
        if getattr(rs, "thumbnail", True):
            self.best_thumbnail(out_path, dur)
        if rs.qc_frames:
            self.qc_frames(out_path, segs)
        return out_path

    def _make_video(self, project: Project, audio_path: str, out_path: str, seed: Optional[int] = None,
                    loop_cache: Optional[dict] = None, subtitle_file: Optional[str] = None) -> str:
        self.reset()
        self._logo_tag = self._logo_tag_of(project)
        self._restyle = False
        self._hill_spec = None             # Hill spectrum / captions: only for the finished video they were made for
        self._hill_caps = None
        self._au_text = None               # author format: title / captions / subscribe, light effect, colour match
        self._au_fx = None
        self._au_ref = None
        self.cm_burned = False
        self._cm_restyle = None            # 14 Dec 2026: Caption Maker captions inside a finished-video (look) render
        # 10 Dec 2026 (Arjun: one encode instead of two): Caption Maker's .ass of this voice (made before the render by
        # make_captions.py) is burned INSIDE this render - only for a new video made from footage (mode "unique"), where
        # the picture is encoded anyway. Loop / finished-video modes copy the picture: they keep the old way.
        cm = getattr(self, "cm_ass", None)
        if cm and os.path.exists(cm) and Path(audio_path).suffix.lower() not in VIDEO_EXT and project.render.mode == "unique":
            try:
                import cm_ass
                self._hill_caps = cm_ass.CMAss(cm, getattr(self, "cm_fontsdir", "") or "")
                self.cm_burned = True
                self.recipe_cm = f"Caption Maker captions inside the render ({len(self._hill_caps.items)} lines, one encode)"
                self.log(self.recipe_cm)
            except Exception as e:
                self.log(f"Caption Maker captions could not be read ({e}) - the video goes to Caption Maker after")
                self._hill_caps = None
        elif cm and os.path.exists(cm) and Path(audio_path).suffix.lower() in VIDEO_EXT:
            # 14 Dec 2026 (Arjun: "abo 2 3 choti render hudaina haina?"): a finished video (Video Maker -> Ambient look) is
            # re-encoded by the look anyway - its Caption Maker captions are burned in that same render (no 3rd encode)
            try:
                import cm_ass
                self._cm_restyle = cm_ass.CMAss(cm, getattr(self, "cm_fontsdir", "") or "")
            except Exception as e:
                self.log(f"Caption Maker captions could not be read ({e}) - the video goes to Caption Maker after")
                self._cm_restyle = None
        self._video_seed = seed if seed is not None else random.randrange(1 << 30)
        _rs0 = project.render
        self._cut_rule = ((max(0.5, float(_rs0.cut_min)), max(float(_rs0.cut_min) + 0.1, float(_rs0.cut_max)),
                           random.Random(self._video_seed ^ 0xC07)) if getattr(_rs0, "cut_random", False) else None)
        self._nat_total = None
        self.recipe = {}
        if self.cm_burned:
            self.recipe["captions"] = "Caption Maker (inside the render)"
        self._lib_pick = {}
        pre = getattr(self, "keep_picks", None)
        if pre and seed is not None:
            # ⟲ Again (Arjun, 5 Nov 2026): the parts he keeps the same (colour / effects) come back exactly as before
            kinds = set()
            for kd, sd, v in pre:
                try:
                    self._lib_pick[(str(kd), int(sd))] = list(v) if isinstance(v, list) else v
                    kinds.add("effects" if kd == "fx" else "colour")
                except Exception:
                    pass
            if kinds:
                self.log("made again: the same " + " + ".join(sorted(kinds)) + " as before")
        if Path(audio_path).suffix.lower() in VIDEO_EXT:
            return self._restyle_video(project, audio_path, out_path)   # a finished video: only the look is added
        self._step("footage")
        self._audio_segs = None
        footage = self._footage_only(project)
        if footage and getattr(project.render, "match_source", False):
            self._match_source(project, footage)
        if not footage:
            raise RuntimeError("No footage selected.")
        self._footage_owner_check(project, footage)
        rs = project.render
        if rs.mode == "unique":
            adur = media_duration(self.ffprobe, audio_path)
            if adur <= 0:
                raise RuntimeError("Audio duration is zero: " + audio_path)
            self._video_dur = adur                     # moving watermark: a short video still gets its crossing
            self._author_prepare(project, audio_path, adur)
            STRETCH_MAX = 1.12        # footage a little short -> play it up to 12 % slower (never repeat it)
            import copy as _cp
            c = self._cursor_for(footage, seed)
            c_global = _cp.deepcopy(c)
            reuse = getattr(self, "reuse_cursor", None)
            self.reuse_cursor = None
            reused = False
            if reuse and not rs.allow_footage_repeat and reuse.get("order") == c.get("order") and \
                    int(reuse.get("round", 0)) == int(c.get("round", 0)) and all(os.path.exists(f) for f in reuse["order"]) and \
                    (int(reuse.get("index", 0)), float(reuse.get("offset", 0))) <= (int(c.get("index", 0)), float(c.get("offset", 0))):
                # ⟲ Again: the video is made again on ITS OWN footage (the old file is replaced, not uploaded twice)
                c = _cp.deepcopy(reuse)
                reused = True
                self.log("made again on the same footage as before - no new footage is used")
            gap0 = 0.0
            if not reused:
                # Arjun (20 Oct 2026): 1-2 min are thrown away BEFORE each video, so it never starts right where the
                # last video (or a record from another PC / typed by hand / the cut file) ended
                gap0 = self.footage_gap(audio_path)
                self.cursor_skip(c, gap0)
                self.log(f"footage: {gap0:.0f} s skipped first (thrown away, never used) - this video never starts "
                         f"where the last one ended")
                self.recipe["skipped_first"] = f"{gap0:.0f} s"
            if not rs.allow_footage_repeat and not reused:
                have = self.fresh_footage_left(footage) - gap0
                if have < adur / STRETCH_MAX:
                    raise RuntimeError(f"Not enough fresh footage: need {fmt_time(adur)}, only {fmt_time(have)} left. "
                                       "Add more footage (or reset the footage position).")
            self.last_cursor_start = _cp.deepcopy(c)
            need = adur
            if rs.ft_speed:
                need = adur * (1.05 if rs.safe_mode else 1.1)   # worst case: faster playback eats more source
            stretch = 1.0
            if not rs.allow_footage_repeat:
                import copy
                probe = copy.deepcopy(c)
                got = self.plan_unique(footage, need, probe, False, False, partial=True)
                have_src = sum(float(g["length"]) for g in got)
                if have_src < need - 0.05:
                    if have_src < adur / STRETCH_MAX:
                        raise RuntimeError(f"Not enough fresh footage: need {fmt_time(adur)}, only {fmt_time(have_src)} "
                                           "left. Add more footage (or reset the footage position).")
                    stretch = max(1.0 / STRETCH_MAX, (have_src - 0.05) / adur)
                    need = adur
                    self.log(f"footage {fmt_time(have_src)} for a {fmt_time(adur)} voice -> played "
                             f"{(1 - stretch) * 100:.1f}% slower so nothing repeats")
                    self.recipe["footage_speed"] = f"{stretch:.3f}x (stretched, no repeat)"
            xf = bool(rs.ft_crossfade and rs.ft_crossfade_sec > 0 and not rs.ft_speed and stretch == 1.0)
            if xf:
                # every shot dissolves into the next: each dissolve overlaps D seconds, so plan a bit more footage
                import copy
                D = float(rs.ft_crossfade_sec)
                c0 = copy.deepcopy(c)
                for _try in range(6):
                    c = copy.deepcopy(c0)
                    segs = self.plan_unique(footage, need, c, rs.allow_footage_repeat, False)
                    pieces = self._shot_pieces(segs, D)
                    total = sum(p["length"] for p in pieces) - D * max(0, len(pieces) - 1)
                    if total >= adur - 0.05:
                        break
                    need += (adur - total) * 1.15 + D * 3
                # cut the plan to exactly the voice length
                keep, out_t = [], 0.0
                for i, p in enumerate(pieces):
                    contrib = p["length"] - (D if keep else 0.0)
                    if out_t + contrib >= adur:
                        p = dict(p)
                        p["length"] = (adur - out_t) + (D if keep else 0.0)
                        if p["length"] < (2 * D + 0.05 if keep else 0.5) and keep:
                            keep[-1]["length"] += 0  # last bit too short to dissolve -> previous shot is held
                            p["length"] = max(p["length"], 2 * D + 0.05)
                        keep.append(p)
                        out_t = adur
                        break
                    keep.append(p)
                    out_t += contrib
                segs = keep
                self.recipe["transitions"] = f"{max(0, len(segs) - 1)} dissolves of {D:.1f}s"
            elif stretch < 1.0:
                segs = self.plan_unique(footage, adur * stretch, c, False, False, partial=True)
                for sg in segs:
                    sg["length"] = float(sg["length"]) / stretch     # output seconds (source = length x speed)
                self._force_speed = stretch
            else:
                segs = self.plan_unique(footage, need, c, rs.allow_footage_repeat, False)
            try:
                names = []
                for sg in segs:
                    n_ = os.path.basename(sg.get("path", "") if isinstance(sg, dict) else "")
                    if n_ and n_ not in names:
                        names.append(n_)
                self.recipe["footage"] = names[:12]
                self._seg0 = (segs[0].get("path"), float(segs[0].get("start", 0))) if segs else None
                self._audio_segs = [dict(x) for x in segs]
                self._tl = {"mode": "unique", "segs": [dict(x) for x in segs], "D": float(rs.ft_crossfade_sec) if xf else 0.0}
            except Exception:
                pass
            parts = rs.parallel_parts if rs.parallel_parts > 0 else max(1, min(6, (os.cpu_count() or 4) // 2))
            parts = int(min(parts, max(1, adur // (max(1.0, rs.part_minutes) * 60))))
            simple = not (rs.ft_speed or subtitle_file)
            cm = float(getattr(rs, "look_change_min", 0.0) or 0.0)
            chap = None
            if cm > 0 and simple and not xf and rs.look_random and rs.look_style == "library" and adur > cm * 60 * 1.6:
                chap = self._plan_chapters(segs, adur, cm)
            def _render_all():
                if chap and len(chap) > 1:
                    workers = rs.parallel_parts if rs.parallel_parts > 0 else max(1, min(6, (os.cpu_count() or 4) // 2))
                    self.recipe["chapters"] = f"{len(chap)} (new colour + effects about every {cm:g} min)"
                    self.render_unique_parallel(project, segs, audio_path, adur, out_path, workers, subtitle_file,
                                                chapters=chap)
                elif parts > 1 and simple:
                    self.render_unique_parallel(project, segs, audio_path, adur, out_path, parts, subtitle_file,
                                                dissolve=float(rs.ft_crossfade_sec) if xf else 0.0)
                else:
                    self.render_unique(project, segs, audio_path, adur, out_path, subtitle_file)
            try:
                _render_all()
            except Cancelled:
                raise
            except Exception as e_:
                # no automatic CPU any more (Arjun, 23 Oct): the video stops and says why. CPU only by hand
                # (Queue -> "GPU render" off).
                if self.recipe.get("render") == "GPU" and not self._stop.is_set():
                    raise RuntimeError("GPU render failed - " + str(e_)[:600] +
                                       "  (to make it on the CPU: Queue -> GPU render OFF, then Retry)") from e_
                raise
            self._step("finish")
            self.verify_output(out_path, adur)      # first the check: a failed video does not eat footage
            ahead = (int(c.get("index", 0)), float(c.get("offset", 0))) > \
                    (int(c_global.get("index", 0)), float(c_global.get("offset", 0)))
            if not reused or ahead:
                self._store_cursor(footage, c)       # made again: the position only moves on, never back
                try:
                    nxt = c["order"][int(c["index"])] if int(c.get("index", 0)) < len(c.get("order", [])) else ""
                    self.write_records(footage, c, {
                        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "video": re.sub(r"\.part\.mp4$", "", os.path.basename(out_path), flags=re.I),
                        "voice": os.path.basename(audio_path),
                        "channel": "" if (getattr(self, "channel", "") or "default") == "default" else self.channel,
                        "voice_len": round(adur, 2),
                        "used": [{"path": g["path"], "file": os.path.basename(g["path"]), "from": round(float(g["start"]), 2),
                                  "to": round(float(g["start"]) + float(g["length"]), 2)} for g in segs if not g.get("is_image")],
                        "skipped_first": round(gap0, 1),
                        "ended_at": (os.path.basename(nxt) + " " + fmt_time(float(c.get("offset", 0)))) if nxt else "all used"})
                except Exception as e_:
                    self.log(f"footage record not written: {e_}")
            if getattr(rs, "thumbnail", True):
                self.best_thumbnail(out_path, adur)
            if rs.qc_frames:
                self.qc_frames(out_path, segs)
            if (rs.trim_used_footage or getattr(rs, "move_used_footage", False)) and (not reused or ahead) \
                    and not getattr(rs, "footage_cut_after", False):
                try:
                    self.trim_used_footage(footage, c, cut=bool(rs.trim_used_footage))
                except Cancelled:
                    raise
                except Exception as e:
                    self.log(f"trim used footage failed (cursor kept): {e}")
            return out_path
        workdir, own = self._work_dir("loop")
        try:
            loop_path = os.path.join(workdir, "loop.mp4")
            if loop_cache and loop_cache.get("path") and os.path.exists(loop_cache["path"]) and \
                    not rs.new_order_each_video:
                loop_path, loop_len = loop_cache["path"], loop_cache["len"]
                self.log("reusing visual loop")
                self._tl = dict(loop_cache.get("tl") or {}, loop_len=loop_len)
            else:
                segs = self.plan_loop(footage, rs, seed)
                loop_len = self.render_loop(project, segs, loop_path)
                self._tl = {"mode": "loop", "segs": [dict(x) for x in segs], "D": float(rs.crossfade), "loop_len": loop_len}
                if loop_cache is not None:
                    loop_cache["tl"] = dict(self._tl)
                if loop_cache is not None and not rs.new_order_each_video:
                    keep = os.path.join(os.path.dirname(out_path), "_loop_cache.mp4")
                    shutil.copy2(loop_path, keep)
                    loop_cache["path"], loop_cache["len"] = keep, loop_len
            self.assemble(loop_path, loop_len, audio_path, out_path, project, workdir)
            if rs.qc_frames:
                self.qc_frames(out_path)
            return out_path
        finally:
            if own:
                shutil.rmtree(workdir, ignore_errors=True)

    # ---- fast LUT: .cube with strength baked in (cached)
    def cube_with_strength(self, lut_path: str, strength: float, size: int = 33) -> Optional[str]:
        try:
            import numpy as np
            from PIL import Image
        except Exception:
            return None
        try:
            st_ = os.stat(lut_path)
            key = f"{abs(hash((os.path.abspath(lut_path), st_.st_size, int(st_.st_mtime), round(strength, 2)))) & 0xFFFFFFFF:08x}"
            cache = self.app_dir / "cache"
            cache.mkdir(exist_ok=True)
            out = cache / f"lut_{key}.cube"
            if out.exists():
                return str(out)
            ext = Path(lut_path).suffix.lower()
            g = np.linspace(0.0, 1.0, size, dtype=np.float32)
            B, G, R = np.meshgrid(g, g, g, indexing="ij")          # order: b outer, g, r inner (cube format)
            ident = np.stack([R, G, B], axis=-1).reshape(-1, 3)
            if ext in IMAGE_EXT:
                im = np.asarray(Image.open(lut_path).convert("RGB"), dtype=np.float32) / 255.0
                side = im.shape[0]
                L = int(round(side ** (1 / 3)))           # hald level: side = L^3
                N = L * L
                if N * N * N != side * side:
                    N = int(round((side * side) ** (1 / 3)))
                ri = np.clip(np.rint(ident[:, 0] * (N - 1)), 0, N - 1).astype(np.int64)
                gi = np.clip(np.rint(ident[:, 1] * (N - 1)), 0, N - 1).astype(np.int64)
                bi = np.clip(np.rint(ident[:, 2] * (N - 1)), 0, N - 1).astype(np.int64)
                idx = ri + gi * N + bi * N * N
                flat = im.reshape(-1, 3)
                mapped = flat[idx]
            elif ext == ".cube":
                vals, sz = [], 0
                for line in open(lut_path, encoding="utf-8", errors="ignore"):
                    t = line.strip()
                    if t.upper().startswith("LUT_3D_SIZE"):
                        sz = int(t.split()[-1])
                    elif t and t[0] in "0123456789.-":
                        vals.append([float(x) for x in t.split()[:3]])
                if not sz or len(vals) < sz ** 3:
                    return None
                tab = np.asarray(vals[: sz ** 3], dtype=np.float32).reshape(sz, sz, sz, 3)  # [b][g][r]
                ri = np.clip(np.rint(ident[:, 0] * (sz - 1)), 0, sz - 1).astype(np.int64)
                gi = np.clip(np.rint(ident[:, 1] * (sz - 1)), 0, sz - 1).astype(np.int64)
                bi = np.clip(np.rint(ident[:, 2] * (sz - 1)), 0, sz - 1).astype(np.int64)
                mapped = tab[bi, gi, ri]
            else:
                return None
            mixed = ident * (1 - strength) + mapped * strength
            with open(out, "w", encoding="utf-8") as f:
                f.write(f"TITLE \"aavm\"\nLUT_3D_SIZE {size}\n")
                f.write("\n".join(f"{r:.5f} {g:.5f} {b:.5f}" for r, g, b in np.clip(mixed, 0, 1)))
                f.write("\n")
            return str(out)
        except Exception as e:
            self.log(f"fast LUT failed ({e}); using slow path")
            return None

    def gradient_png(self, W: int, H: int, c1: str, c2: str, x0: int, y0: int, x1: int, y1: int) -> str:
        cache = self.app_dir / "cache"
        cache.mkdir(exist_ok=True)
        out = cache / f"grad_{W}x{H}_{c1.lstrip('#')}_{c2.lstrip('#')}_{x0}_{y0}_{x1}_{y1}.png"
        if not out.exists():
            cmd = [self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                   f"gradients=s={W}x{H}:c0=0x{c1.lstrip('#')}:c1=0x{c2.lstrip('#')}:x0={x0}:y0={y0}:x1={x1}:y1={y1}:nb_colors=2:speed=0.0001",
                   "-frames:v", "1", str(out)]
            subprocess.run(cmd, timeout=60, **_popen_kwargs())
        return str(out)

    # ---- seamless effect loops (end crossfades into start, cached once)
    _bake_lock = threading.Lock()

    def _bake_luma_fx(self, loop_path: str, W: int, H: int, F: int, spd: float, op: float) -> Optional[str]:
        """speed: a 'luma' effect (petals, snow, leaves...) made ONCE per video into a small lossless clip with its
        alpha already in it (FFV1 yuva420p).  The render then only overlays it - the 8 colour conversions per frame
        (RGB, grey, alpha, unpremultiply...) over 4 hours are gone.  Same picture.  None = use the old way."""
        try:
            st = os.stat(loop_path)
            d = self.app_dir / "cache" / "fxbake"
            d.mkdir(parents=True, exist_ok=True)
            key = hashlib.sha1(f"{os.path.abspath(loop_path)}|{st.st_size}|{int(st.st_mtime)}|{W}x{H}@{F}|"
                               f"{spd:.4f}|{op:.3f}|v1".encode()).hexdigest()[:16]
            out = d / f"fx_{key}.mkv"
            with Engine._bake_lock:
                if out.exists() and out.stat().st_size > 1000:
                    return str(out)
                now = time.time()
                for old in d.glob("fx_*.mkv"):              # baked clips of old videos - not needed any more
                    try:
                        if now - old.stat().st_mtime > 3 * 86400:
                            old.unlink()
                    except OSError:
                        pass
                for t in d.glob("*.tmp.mkv"):
                    try:
                        t.unlink()
                    except OSError:
                        pass
                pts = f"setpts={1/spd:.4f}*PTS," if abs(spd - 1.0) > 1e-3 else ""
                fc = (f"[0:v]{pts}fps={F},scale={W}:{H},format=gbrp,split[fc][fa];"
                      f"[fa]format=gray,lut=y='min(255,val*2.4)'[fl];[fc]format=gbrap[fcr];"
                      f"[fcr][fl]alphamerge,unpremultiply=inplace=1,format=rgba,colorchannelmixer=aa={op:.3f},"
                      f"format=yuva420p[o]")
                tmp = d / f"fx_{key}.tmp.mkv"
                t0 = time.time()
                p = subprocess.run([self.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-i", loop_path,
                                    "-filter_complex", fc, "-map", "[o]", "-an", "-c:v", "ffv1", "-level", "3",
                                    "-slices", "16", "-slicecrc", "0", "-g", "1", "-fs", str(2_000_000_000), str(tmp)],
                                   timeout=900, **_popen_kwargs())
                if p.returncode != 0 or not tmp.exists():
                    self.log(f"effect bake skipped ({(p.stderr or '').strip()[-160:]}) - old way")
                    return None
                dl, db = self.duration(loop_path) / max(0.25, spd), media_duration(self.ffprobe, str(tmp))
                if db <= 0 or abs(db - dl) > 1.0:          # cut short (file size cap) or broken -> old way
                    self.log(f"effect bake not complete ({db:.1f}s of {dl:.1f}s) - old way")
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    return None
                os.replace(tmp, out)
                self.log(f"effect ready for fast render: {os.path.basename(loop_path)} "
                         f"({time.time() - t0:.0f}s, {out.stat().st_size // 1_000_000} MB)")
                return str(out)
        except Exception as e:
            self.log(f"effect bake skipped: {e}")
            return None

    def seamless_effect(self, path: str, fade: float = 1.5) -> str:
        if Path(path).suffix.lower() in IMAGE_EXT:
            return path
        try:
            st = os.stat(path)
        except OSError:
            return path
        L = self.duration(path)
        if L < fade * 3 + 0.5:
            return path
        cache = self.app_dir / "cache"
        cache.mkdir(exist_ok=True)
        key = f"{zlib.crc32(f'{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}'.encode()):08x}"
        out = cache / f"fxloop_{key}.mp4"
        if out.exists():
            return str(out)
        D = fade
        fc = (f"[0:v]trim=start={D:.3f},setpts=PTS-STARTPTS[a];"
              f"[1:v]trim=duration={D:.3f},setpts=PTS-STARTPTS[b];"
              f"[a][b]xfade=transition=fade:duration={D:.3f}:offset={L-2*D:.3f},format=yuv420p[v]")
        args = ["-i", path, "-i", path, "-filter_complex", fc, "-map", "[v]", "-an",
                "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-g", "30", "-movflags", "+faststart", str(out)]
        self.log(f"making seamless loop: {os.path.basename(path)}")
        try:
            self._run(args, L - D, "effect loop")
        except Cancelled:
            raise
        except Exception as e:
            self.log(f"seamless loop failed, using original: {e}")
            return path
        return str(out)

    # ---- LUT capture helpers (CapCut / Filmora filter -> exact LUT)
    def make_hald_identity(self, out_png: str, level: int = 8) -> str:
        """Identity Hald CLUT image (level 8 = 512x512). Import it into CapCut/Filmora, apply the filter, export."""
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"haldclutsrc={level}",
               "-frames:v", "1", "-pix_fmt", "rgb24", out_png]
        p = subprocess.run(cmd, **_popen_kwargs())
        if p.returncode != 0:
            raise RuntimeError("hald image failed: " + p.stderr.strip()[:200])
        return out_png

    def make_random_filter(self, out_png: str, seed: int) -> str:
        """A new, unique colour look from random (but tasteful) parameters -> Hald LUT png."""
        r = random.Random(seed)
        warm = r.uniform(-0.10, 0.12)          # + warm / - cool
        tintg = r.uniform(-0.04, 0.05)
        sat = r.uniform(0.75, 1.15)
        con = r.uniform(0.9, 1.14)
        bri = r.uniform(-0.04, 0.04)
        gam = r.uniform(0.94, 1.08)
        lift = r.uniform(0.0, 0.12)            # faded blacks
        roll = r.uniform(0.88, 1.0)            # soft highlights
        split = r.uniform(-0.06, 0.06)         # shadows/highlights split tone
        vf = (f"colorbalance=rs={warm:.3f}:gs={tintg:.3f}:bs={-warm:.3f}:rm={warm*0.6:.3f}:bm={-warm*0.6:.3f}"
              f":rh={split:.3f}:bh={-split:.3f},"
              f"curves=master='0/{lift:.3f} 0.5/0.5 1/{roll:.3f}',"
              f"eq=saturation={sat:.3f}:contrast={con:.3f}:brightness={bri:.3f}:gamma={gam:.3f},format=rgb24")
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "haldclutsrc=8",
               "-frames:v", "1", "-vf", vf, out_png]
        p = subprocess.run(cmd, **_popen_kwargs())
        if p.returncode != 0:
            raise RuntimeError("random filter failed: " + p.stderr.strip()[:200])
        return out_png

    def extract_hald_from_video(self, video_or_image: str, out_png: str, level: int = 8) -> str:
        """Take the filtered Hald image back out of an exported clip (middle frame), ready for haldclut."""
        size = level ** 3
        d = 0.0
        if Path(video_or_image).suffix.lower() not in IMAGE_EXT:
            d = self.duration(video_or_image)
        args = ["-hide_banner", "-y", "-loglevel", "error"]
        if d > 0:
            args += ["-ss", f"{d/2:.3f}"]
        args += ["-i", video_or_image, "-frames:v", "1",
                 "-vf", f"scale={size}:{size}:flags=neighbor,format=rgb24", out_png]
        p = subprocess.run([self.ffmpeg] + args, **_popen_kwargs())
        if p.returncode != 0 or not os.path.exists(out_png):
            raise RuntimeError("could not read the filtered image: " + p.stderr.strip()[:200])
        return out_png

    # ---- one composed frame (live preview in the app)
    def make_frame(self, project: Project, out_png: str, seed: Optional[int] = None, width: int = 960) -> str:
        """Render ONE frame with everything applied (effects, filter, frame, logos, look) — fast."""
        self._preview_still = True
        try:
            return self._make_frame(project, out_png, seed, width)
        finally:
            self._preview_still = False

    def _make_frame(self, project: Project, out_png: str, seed: Optional[int] = None, width: int = 960) -> str:
        self.reset()
        self._video_seed = seed if seed is not None else random.randrange(1 << 30)
        self._nat_total = None
        footage = self._footage_only(project)
        rs = project.render
        W, H, F = rs.width, rs.height, rs.fps
        rng = random.Random(self._video_seed)
        args: list[str] = []
        filters: list[str] = []
        if not footage:
            # v5.9.1: a channel without footage yet (or footage all used): the preview still shows logos, colour,
            # effects and frame on a plain dark plate - before: "No footage selected." and nothing on screen
            args += ["-f", "lavfi", "-t", "0.2", "-i", f"color=c=#26304a:s={W}x{H}:r={F}"]
            filters.append(f"[0:v]vignette=PI/3.2,format=yuv420p[c0]")
        else:
            vids = [f for f in footage if Path(f).suffix.lower() not in IMAGE_EXT]
            src = rng.choice(vids or footage)
            is_img = Path(src).suffix.lower() in IMAGE_EXT
            d = 0 if is_img else self.duration(src)
            t = rng.uniform(1.0, max(1.0, d - 2.0)) if d > 3 else 0.0
            if is_img:
                args += ["-loop", "1", "-framerate", str(F), "-t", "0.2", "-i", src]
            else:
                args += ["-ss", f"{t:.3f}", "-t", "0.2", "-i", src]
            filters.append(f"[0:v]fps={F},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=yuv420p[c0]")
        cur, idx = self._post_chain(project, args, filters, "c0", 1)
        filters.append(f"[{cur}]scale={width}:-2[out]")
        out_args = ["-map", "[out]", "-frames:v", "1", "-update", "1", out_png]
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-nostdin", "-loglevel", "error"] + args + \
              ["-filter_complex", ";".join(filters)] + out_args
        kw = _popen_kwargs()
        p = subprocess.run(cmd, timeout=120, **kw)
        if p.returncode != 0:
            raise RuntimeError("preview failed: " + (p.stderr or "").strip()[-300:])
        return out_png

    # ---- moving-logo preview: one crossing exactly as the video will show it (same code, same seed)
    def make_logo_motion_preview(self, project: Project, out_path: str, seed: Optional[int] = None, n: int = 0,
                                 width: int = 640, video_minutes: float = 240.0) -> dict:
        drift = [o for o in project.overlays if o.enabled and (o.motion or "none") == "drift"
                 and ((o.kind == "image" and o.path and os.path.exists(o.path)) or (o.kind == "text" and (o.text or "").strip()))]
        if not drift:
            raise RuntimeError("No moving logo - set a logo to 'Moves across now and then' first.")
        rs = project.render
        self._video_seed = seed if seed is not None else random.randrange(1 << 30)
        self._video_dur = max(60.0, float(video_minutes) * 60.0)
        self._preview_still = False
        rw, rh = max(16, int(rs.width or 1920)), max(16, int(rs.height or 1080))
        W = max(320, int(width)) // 2 * 2
        H = max(180, int(round(W * rh / rw))) // 2 * 2
        F = 30
        sc = W / rw
        # which crossing: windows of the first moving logo
        k_of = {}
        k = 0
        for o in project.overlays:
            if not o.enabled:
                continue
            k_of[id(o)] = k
            k += 1
        k0 = k_of[id(drift[0])]
        self._effect_offset = 0.0
        self._drift_expr(project, drift[0], k0, "w", "h", "W", "H", "t")
        wins = self._drift_win.get(k0) or []
        if not wins:
            raise RuntimeError("The moving logo never crosses in this length.")
        n = max(0, min(int(n), len(wins) - 1))
        t0, d0, sa, sb = wins[n]
        self._effect_offset = max(0.0, t0 - 1.0)
        length = d0 + 2.0
        # background: a real picture from this channel's footage (random place), else dark grey
        args, filters = [], []
        bg = None
        foot = [f for f in self._footage_only(project) if Path(f).suffix.lower() in VIDEO_EXT | IMAGE_EXT]
        if foot:
            r = random.Random(self._video_seed)
            f = r.choice(foot)
            bgp = self.app_dir / "cache" / "logo_motion_bg.jpg"
            try:
                if Path(f).suffix.lower() in IMAGE_EXT:
                    bg = f
                else:
                    L = self.duration(f) or 10.0
                    subprocess.run([self.ffmpeg, "-v", "error", "-y", "-ss", f"{L * r.uniform(0.1, 0.9):.2f}", "-i", f,
                                    "-frames:v", "1", "-vf", f"scale={W}:{H}", str(bgp)], timeout=60, **_popen_kwargs())
                    bg = str(bgp) if bgp.exists() else None
            except Exception:
                bg = None
        if bg:
            args += ["-loop", "1", "-framerate", str(F), "-i", bg]
            filters.append(f"[0:v]scale={W}:{H},setsar=1,format=yuv420p[bg]")
        else:
            args += ["-f", "lavfi", "-i", f"color=c=0x2a2a2e:s={W}x{H}:r={F}"]
            filters.append("[0:v]format=yuv420p[bg]")
        idx, cur, k = 1, "bg", 0
        for ov in project.overlays:
            if not ov.enabled:
                continue
            mot = ov.motion or "none"
            if ov.kind == "image" and ov.path and os.path.exists(ov.path):
                lw = max(8, int(W * max(1.0, min(80.0, float(ov.width_pct))) / 100.0))
                op = max(0.0, min(1.0, float(ov.opacity)))
                args += ["-loop", "1", "-framerate", str(F), "-i", ov.path]
                if mot == "drift":
                    self._smooth_drift_logo(project, ov, k, idx, cur, lw, op, W, H, F, filters, args)
                else:
                    still = self._logo_still(ov.path, lw, self._logo_h(ov.path, lw), op)
                    if still:
                        args[-1] = still
                        filters.append(f"[{idx}:v]format=rgba[lg{k}]")
                    else:
                        filters.append(f"[{idx}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa={op:.3f}[lg{k}]")
                    if mot == "hop":
                        x, y = self._hop_expr(project, ov, k, "w", "h", "W", "H", "t")
                        filters.append(f"[{cur}][lg{k}]overlay=x='{x}':y='{y}':eval=frame:format=auto,format=yuv420p[vo{k}]")
                    else:
                        x, y = self._pos_expr(ov.position, int(ov.margin_x * sc), int(ov.margin_y * sc), "w", "h", "W", "H",
                                              ov.x_pct, ov.y_pct)
                        filters.append(f"[{cur}][lg{k}]overlay={x}:{y}:format=auto,format=yuv420p[vo{k}]")
                cur = f"vo{k}"
                idx += 1
            k += 1
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-nostdin", "-loglevel", "error"] + args + \
              ["-filter_complex", ";".join(filters), "-map", f"[{cur}]", "-t", f"{length:.2f}", "-r", str(F),
               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
               "-threads", "2", out_path]
        # a 4-hour moving-logo graph is very long - it goes in as a script file (Windows refuses long commands)
        p = subprocess.run(self._fit_cmd(cmd), timeout=600, **_popen_kwargs())
        if p.returncode != 0:
            raise RuntimeError("moving-logo preview failed: " + (p.stderr or "").strip()[-300:])
        gmin, gmax = sorted((float(drift[0].drift_gap_min), float(drift[0].drift_gap_max)))
        return {"seed": self._video_seed, "n": n, "count": len(wins), "start": t0, "dur": d0, "from": sa, "to": sb,
                "starts": [w[0] for w in wins[:8]], "gap": [gmin, gmax]}

    # ---- exact preview: the real render path on a footage file / second you choose (no audio needed)
    def make_exact_preview(self, project: Project, footage_file: str, start: float, seconds: float, out_path: str,
                           seed: Optional[int] = None) -> str:
        self.reset()
        self._remember_lib = False
        self._video_seed = seed if seed is not None else random.randrange(1 << 30)
        self._nat_total = None
        self.recipe = {}
        self._lib_pick = {}
        is_img = Path(footage_file).suffix.lower() in IMAGE_EXT
        d = 1e9 if is_img else self.duration(footage_file)
        start = max(0.0, min(float(start), max(0.0, d - 2.0)))
        length = max(2.0, min(float(seconds), d - start))
        silent = self.app_dir / "cache" / f"silence_{int(length)}.wav"
        if not silent.exists():
            silent.parent.mkdir(exist_ok=True)
            subprocess.run([self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=48000:cl=stereo", "-t", f"{length:.2f}", str(silent)], **_popen_kwargs())
        segs = [{"path": footage_file, "start": 0.0 if is_img else start, "length": length, "is_image": is_img}]
        tmp = Project.from_json(project.to_json())
        tmp.render.qc_frames = False
        self.render_unique(tmp, segs, str(silent), length, out_path)
        r = self.recipe
        parts = [r.get("colour") or "", ", ".join(r.get("effects") or []), r.get("look") or ""]
        return " | ".join(x for x in parts if x)

    # ---- preview (short, for checking the look)
    def make_preview(self, project: Project, out_path: str, seconds: float = 20.0, seed: Optional[int] = None) -> str:
        self.reset()
        self._video_seed = seed if seed is not None else random.randrange(1 << 30)
        self._nat_total = None
        footage = self._footage_only(project)
        if not footage:
            raise RuntimeError("No footage selected.")
        rs = RenderSettings(**asdict(project.render))
        rs.loop_minutes = max(0.1, seconds / 60.0)
        rs.quality = "fast"
        tmp = Project.from_json(project.to_json())
        tmp.render = rs
        segs = self.plan_loop(footage, rs, seed)
        self.render_loop(tmp, segs, out_path)
        return out_path
