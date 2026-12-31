"""Channel styles (Arjun, 11 Nov 2026).

  keep_video   one click: the colour + effects + music + natural touch of one made video -> 🔒 on a channel
  get/remove   the style page of a channel: everything 🔒 / ★ / ⊘ on it, each one can be taken off
  copy         one channel's style -> other channels (add to theirs, or replace theirs)
  preview      10 seconds of a colour / effect / natural touch / the whole style on the channel's own footage
               (nothing of the channel is used up, nothing is remembered as "used")
  results      which colour / effect / music / natural touch gets more views - from the channel's OWN YouTube login
               (the sign-in made in Auto Video Posting, official YouTube Data + Analytics API only; never an
               outside source, his rule of 27 Oct 2026)

Called from server.api() for every /api/style/... path: handle(path, body, server_module)."""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

S = None                         # the server module (set by handle)

NAT = {"hand-held": "nat_camera", "breathing light": "nat_light", "towards evening": "nat_day",
       "towards night": "nat_day", "lens glow": "nat_glow", "fine grain": "nat_grain"}
NAT_FLAGS = ("nat_camera", "nat_light", "nat_day", "nat_glow", "nat_grain")
NAT_LABEL = {"nat_camera": "hand-held", "nat_light": "breathing light", "nat_day": "evening / night mood",
             "nat_glow": "lens glow", "nat_grain": "fine grain"}
LIB_KEYS = ("lib_fx_lock", "lib_fx_fav", "lib_fx_ban", "lib_effects", "lib_look_lock", "lib_look_fav", "lib_look_ban",
            "lib_music_lock", "lib_nat_lock", "lib_look_fav_only", "lib_fx_fav_only")
WHAT = {"look": "colour", "fx": "effect", "music": "music", "nat": "natural touch"}


def handle(path: str, body: dict, srv) -> dict:
    global S
    S = srv
    fn = ROUTES.get(path)
    if not fn:
        return {"ok": False, "error": "unknown: " + path}
    try:
        return fn(body or {}, srv.STATE)
    except Exception as e:                       # never break the app for a style page
        try:
            srv.STATE.log(f"style: {path}: {e}")
        except Exception:
            pass
        return {"ok": False, "error": str(e)[:300]}


# ============================================================================ channel files
def _presets() -> list[str]:
    return sorted((p.stem for p in S.PRESETS_DIR.glob("*.json")), key=str.lower)


def _pfile(ch: str) -> Path:
    return S.PRESETS_DIR / f"{S.safe_name(ch)}.json"


def _read(ch: str, st):
    """the channel as it is now (the open channel: its working copy, unsaved edits included)"""
    if ch and ch == st.preset:
        return st.project
    f = _pfile(ch)
    if not ch or not f.exists():
        return None
    return S.Project.from_json(f.read_text(encoding="utf-8"))


def _write(ch: str, st, mutate) -> bool:
    """change one channel: its file + (when it is open) its working copy - no 💾 Save needed"""
    f = _pfile(ch)
    if not f.exists():
        return False
    with st.lock:
        p_ = S.Project.from_json(f.read_text(encoding="utf-8"))
        mutate(p_)
        f.write_text(p_.to_json(), encoding="utf-8")
        if ch == st.preset:
            mutate(st.project)
    return True


def _new_channel(name: str, base_ch: str, st) -> str:
    """➕ a new channel: a copy of base_ch's settings with an empty 🔒 ★ ⊘ list (like the library dialog)"""
    nm = S.safe_name(name).strip() if name.strip() else ""
    if not nm:
        return ""
    f = S.PRESETS_DIR / f"{nm}.json"
    if f.exists():
        return nm
    src = _pfile(base_ch) if base_ch else None
    pr = S.Project.from_json(src.read_text(encoding="utf-8")) if src and src.exists() else S.Project()
    pr.audio_files = []
    pr.lib_fx_fav, pr.lib_fx_ban, pr.lib_look_fav, pr.lib_look_ban = [], [], [], []
    pr.lib_fx_lock, pr.lib_look_lock, pr.lib_music_lock, pr.lib_nat_lock = [], "", "", 0
    S.PRESETS_DIR.mkdir(exist_ok=True)
    f.write_text(pr.to_json(), encoding="utf-8")
    st.log(f"channel created: {nm} (a copy of {base_ch or 'the default settings'})")
    return nm


def _open_lib(st) -> dict:
    """what the page must put into its copy of the open channel (so a later 💾 Save does not undo this)"""
    d = json.loads(st.project.to_json())
    return {k: d.get(k) for k in LIB_KEYS + ("music", "render") if k in d}


def _fx_undelete(ids) -> None:
    """an effect deleted from the library before comes back when it is 🔒 / ★ again"""
    fp = S.APP_DIR / "data" / "fx_deleted.json"
    try:
        cur = list(json.loads(fp.read_text(encoding="utf-8")).get("ids", []))
    except Exception:
        return
    keep = [x for x in cur if x not in set(ids)]
    if len(keep) != len(cur):
        fp.write_text(json.dumps({"ids": keep}, indent=1), encoding="utf-8")


def _nat_flags(natural: str) -> set:
    return {NAT[k] for k in NAT for part in str(natural or "").split(",") if part.strip().startswith(k)}


# ============================================================================ names
_NM = {"sig": None, "look": {}, "fx": {}}


def _names() -> dict:
    """id -> the name the pills show (from the made videos' history + the queue)"""
    hf = S.DATA_DIR / "history.jsonl"
    try:
        sig = (hf.stat().st_mtime, hf.stat().st_size, len(S.STATE.queue))
    except OSError:
        sig = (0, 0, len(S.STATE.queue))
    if sig == _NM["sig"]:
        return _NM
    look, fx = {}, {}
    recs = [r.get("recipe") or {} for r in S.read_history(5000)] + [q.get("recipe") or {} for q in list(S.STATE.queue)]
    for rc in recs:
        for x in rc.get("look_used") or []:
            if isinstance(x, dict) and x.get("id") and x.get("name"):
                look[x["id"]] = x["name"]
        for x in rc.get("fx_used") or []:
            if isinstance(x, dict) and x.get("id") and x.get("name"):
                fx[x["id"]] = x["name"]
    _NM.update(sig=sig, look=look, fx=fx)
    return _NM


def look_name(lid: str) -> str:
    lid = str(lid or "")
    n = _names()["look"].get(lid)
    if n:
        return n
    if lid.startswith("rec:"):
        try:
            r = next((x for x in (S.STATE.engine._recipes() or {}).get("recipes", []) if x.get("id") == lid[4:]), None)
            if r:
                return f"Filmora recipe {r['id']}: " + " + ".join(r.get("layers", []))
        except Exception:
            pass
        return "Filmora recipe " + lid[4:]
    if lid.startswith("lut:bank:"):
        return "Facebook look: " + lid[9:].replace("_", " ")
    if lid.startswith("lut:"):
        return "Look: " + os.path.splitext(os.path.basename(lid[4:]))[0].replace("_", " ")
    try:
        return S.looklib.name_of(lid)
    except Exception:
        return " · ".join(x for x in lid.split("|") if x)


def fx_name(fid: str) -> str:
    fid = str(fid or "")
    n = _names()["fx"].get(fid)
    if n:
        return n
    if fid.startswith("own:"):
        return os.path.splitext(os.path.basename(fid[4:]))[0].replace("_", " ")
    try:
        if S.STATE.engine:
            return S.STATE.engine.fx_name(fid)
    except Exception:
        pass
    return " · ".join(x for x in fid.split("|")[:3] if x)


# ============================================================================ 1. keep a whole video
def video_parts(q: dict) -> dict:
    """what one made video used: colour, effects, music, natural touch (with names)"""
    rc = q.get("recipe") or {}
    looks = [x.get("id") for x in rc.get("look_used") or [] if isinstance(x, dict) and x.get("id")]
    if not looks:                                 # older videos: from their saved picks
        for pk in q.get("picks") or []:
            if not (isinstance(pk, (list, tuple)) and len(pk) >= 3 and isinstance(pk[2], str)):
                continue
            k, v = pk[0], pk[2]
            if k == "recipe":
                looks.append("rec:" + v)
            elif k in ("look", "look2") and (v.startswith("lut:") or ("|" in v and not re.search(r"^bank:|:[\\/]|[\\/]", v))):
                looks.append(v)
        looks = list(dict.fromkeys(looks))
    fx = [x.get("id") for x in rc.get("fx_used") or [] if isinstance(x, dict) and x.get("id")]
    music = [os.path.basename(str(m)) for m in rc.get("music") or [] if m]
    out = {}
    if looks:
        lu = [x for x in rc.get("look_used") or [] if isinstance(x, dict) and x.get("id") == looks[0]]
        out["look"] = {"id": looks[0], "name": (lu[0].get("name") if lu else "") or look_name(looks[0])}
    if fx:
        out["fx"] = [{"id": f, "name": fx_name(f)} for f in fx[:3]]
    if music:
        out["music"] = {"id": music[0], "name": music[0]}
    if rc.get("nat_seed"):
        out["nat"] = {"id": str(rc["nat_seed"]), "name": rc.get("natural") or "natural touch",
                      "flags": sorted(_nat_flags(rc.get("natural")))}
    return out


def _find_video(body, st):
    """a video from the Queue (index) or from Made videos (t = its history time)"""
    if body.get("t") not in (None, ""):
        t = str(body["t"])
        for r in reversed(S.read_history(100000)):
            if str(r.get("t")) == t and r.get("status") == "done":
                return {"recipe": r.get("recipe") or {}, "preset": r.get("channel") or "", "audio": r.get("name") or ""}
        return None
    i = int(body.get("index", -1))
    return st.queue[i] if 0 <= i < len(st.queue) else None


def r_video(body, st):
    q = _find_video(body, st)
    if not q:
        return {"ok": False, "error": "video not found"}
    return {"ok": True, "parts": video_parts(q), "channel": q.get("preset") or q.get("channel") or st.preset or "",
            "channels": _presets(), "name": Path(q.get("audio") or q.get("name") or "").stem}


def _apply_parts(p_, parts: dict, want: set) -> None:
    if "look" in want and parts.get("look"):
        lid = parts["look"]["id"]
        p_.lib_look_lock = lid
        p_.lib_look_ban = [x for x in (p_.lib_look_ban or []) if x != lid]
    if "fx" in want and parts.get("fx"):
        ids = [x["id"] for x in parts["fx"]][:3]
        p_.lib_fx_lock = ids                      # this video's effects replace the channel's 🔒 effects
        p_.lib_effects = True
        p_.lib_fx_ban = [x for x in (p_.lib_fx_ban or []) if x not in ids]
    if "music" in want and parts.get("music"):
        m = parts["music"]["id"]
        p_.lib_music_lock = m
        p_.music.skip = [x for x in (p_.music.skip or []) if x.lower() != m.lower()]
    if "nat" in want and parts.get("nat"):
        p_.lib_nat_lock = int(parts["nat"]["id"] or 0)
        fl = set(parts["nat"].get("flags") or [])
        if fl:
            for f_ in NAT_FLAGS:
                if hasattr(p_.render, f_):
                    setattr(p_.render, f_, f_ in fl)


def r_keep_video(body, st):
    q = _find_video(body, st)
    if not q:
        return {"ok": False, "error": "video not found"}
    parts = video_parts(q)
    want = {k for k in (body.get("parts") or ["look", "fx", "music", "nat"]) if k in parts}
    if not want:
        return {"ok": False, "error": "this video has nothing that can be kept (made before this update?)"}
    chs = [c for c, on in (body.get("set") or {}).items() if on]
    made = ""
    if str(body.get("new_name") or "").strip():
        made = _new_channel(str(body["new_name"]), q.get("preset") or st.preset or "", st)
        if made and made not in chs:
            chs.append(made)
    if not chs:
        return {"ok": False, "error": "tick a channel"}
    done = []
    for ch in chs:
        if _write(ch, st, lambda p_: _apply_parts(p_, parts, want)):
            done.append(ch)
    if "fx" in want:
        _fx_undelete([x["id"] for x in parts.get("fx") or []])
    st.save()
    st.log(f"📌 whole style of {Path(q.get('audio') or '').stem} kept for {', '.join(done)}: "
           + " · ".join(f"{WHAT[k]} {', '.join(x['name'] for x in parts[k]) if k == 'fx' else parts[k]['name']}"
                        for k in ("look", "fx", "music", "nat") if k in want))
    return {"ok": bool(done), "changed": done, "made": made, "open_lib": _open_lib(st), "presets": _presets()}


# ============================================================================ 2. the style page of a channel
def r_get(body, st):
    chs = _presets()
    ch = str(body.get("channel") or st.preset or (chs[0] if chs else ""))
    p_ = _read(ch, st)
    if p_ is None:
        return {"ok": True, "channel": "", "channels": chs}
    lk = (p_.lib_look_lock or "").strip()
    out = {
        "look": {"lock": [{"id": lk, "name": look_name(lk)}] if lk else [],
                 "star": [{"id": x, "name": look_name(x)} for x in p_.lib_look_fav or []],
                 "ban": [{"id": x, "name": look_name(x)} for x in p_.lib_look_ban or []]},
        "fx": {"lock": [{"id": x, "name": fx_name(x)} for x in p_.lib_fx_lock or []],
               "star": [{"id": x, "name": fx_name(x)} for x in p_.lib_fx_fav or []],
               "ban": [{"id": x, "name": fx_name(x)} for x in p_.lib_fx_ban or []]},
        "music": {"lock": [{"id": p_.lib_music_lock, "name": p_.lib_music_lock}] if p_.lib_music_lock else [],
                  "ban": [{"id": x, "name": x} for x in p_.music.skip or []]},
        "nat": {"lock": [{"id": str(p_.lib_nat_lock), "name": "natural touch #" + str(p_.lib_nat_lock)[-4:],
                          "parts": [NAT_LABEL[f] for f in NAT_FLAGS if getattr(p_.render, f, False)]}] if p_.lib_nat_lock else []},
    }
    look_mode = getattr(p_.render, "look_style", "") or ""
    return {"ok": True, "channel": ch, "channels": chs, "style": out, "open": ch == st.preset,
            "info": {"look_style": look_mode, "effects_on": bool(p_.lib_effects), "music_folder": p_.music.folder if hasattr(p_.music, "folder") else "",
                     "look_only": bool(getattr(p_, "lib_look_fav_only", False)), "fx_only": bool(getattr(p_, "lib_fx_fav_only", False)),
                     "set": _uses().get(ch, ""), "sets": sorted(_sets()["sets"], key=str.lower)}}


def _remove(p_, kind: str, how: str, iid: str) -> None:
    if kind == "look":
        if how in ("lock", "all") and (how == "all" or (p_.lib_look_lock or "") == iid):
            p_.lib_look_lock = ""
        if how in ("star", "all"):
            p_.lib_look_fav = [] if how == "all" else [x for x in p_.lib_look_fav or [] if x != iid]
        if how in ("ban", "all"):
            p_.lib_look_ban = [] if how == "all" else [x for x in p_.lib_look_ban or [] if x != iid]
    elif kind == "fx":
        if how in ("lock", "all"):
            p_.lib_fx_lock = [] if how == "all" else [x for x in p_.lib_fx_lock or [] if x != iid]
        if how in ("star", "all"):
            p_.lib_fx_fav = [] if how == "all" else [x for x in p_.lib_fx_fav or [] if x != iid]
        if how in ("ban", "all"):
            p_.lib_fx_ban = [] if how == "all" else [x for x in p_.lib_fx_ban or [] if x != iid]
    elif kind == "music":
        if how in ("lock", "all") and (how == "all" or (p_.lib_music_lock or "").lower() == iid.lower()):
            p_.lib_music_lock = ""
        if how in ("ban", "all"):
            p_.music.skip = [] if how == "all" else [x for x in p_.music.skip or [] if x.lower() != iid.lower()]
    elif kind == "nat":
        p_.lib_nat_lock = 0


def r_remove(body, st):
    ch, kind, how, iid = str(body.get("channel") or ""), str(body.get("kind") or ""), str(body.get("how") or ""), str(body.get("id") or "")
    if kind not in WHAT or how not in ("lock", "star", "ban", "all"):
        return {"ok": False, "error": "bad request"}
    if not _write(ch, st, lambda p_: _remove(p_, kind, how, iid)):
        return {"ok": False, "error": "channel not found"}
    st.save()
    nm = look_name(iid) if kind == "look" else fx_name(iid) if kind == "fx" else iid
    st.log(f"{ch}: {WHAT[kind]} {'all ' + {'lock': '🔒', 'star': '★', 'ban': '⊘'}.get(how, '') if how == 'all' else {'lock': '🔒', 'star': '★', 'ban': '⊘'}[how]} taken off"
           + ("" if how == "all" else f": {nm}"))
    return {"ok": True, "open_lib": _open_lib(st)}


def r_clear(body, st):
    """take everything 🔒 ★ ⊘ off a channel (one kind, or all kinds)"""
    ch = str(body.get("channel") or "")
    kinds = [k for k in (body.get("kinds") or list(WHAT)) if k in WHAT]

    def mut(p_):
        for k in kinds:
            _remove(p_, k, "all", "")
    if not _write(ch, st, mut):
        return {"ok": False, "error": "channel not found"}
    st.save()
    st.log(f"{ch}: style cleared ({', '.join(WHAT[k] for k in kinds)})")
    return {"ok": True, "open_lib": _open_lib(st)}


def r_only(body, st):
    """"use only my ★" for colours (kind look) or effects (kind fx) of one channel"""
    ch, kind, on = str(body.get("channel") or ""), str(body.get("kind") or ""), bool(body.get("on"))
    if kind not in ("look", "fx"):
        return {"ok": False, "error": "bad request"}
    attr = "lib_look_fav_only" if kind == "look" else "lib_fx_fav_only"

    def mut(p_):
        setattr(p_, attr, on)
        if kind == "fx" and on:
            p_.lib_effects = True
    if not _write(ch, st, mut):
        return {"ok": False, "error": "channel not found"}
    st.save()
    st.log(f"{ch}: only ★ {'colours' if kind == 'look' else 'effects'} {'ON' if on else 'off'}")
    return {"ok": True, "open_lib": _open_lib(st)}


# ============================================================================ 3. copy a style
def _copy_into(dst, src, kinds: set, replace: bool) -> None:
    def merge(a, b):
        return list(b) if replace else list(dict.fromkeys(list(a or []) + list(b or [])))
    if "look" in kinds:
        if replace or src.lib_look_lock:
            dst.lib_look_lock = src.lib_look_lock or ""
        dst.lib_look_fav = merge(dst.lib_look_fav, src.lib_look_fav)
        dst.lib_look_ban = merge(dst.lib_look_ban, src.lib_look_ban)
        if replace or src.lib_look_fav_only:
            dst.lib_look_fav_only = bool(src.lib_look_fav_only)
        keep = set(dst.lib_look_fav or []) | ({dst.lib_look_lock} if dst.lib_look_lock else set())
        dst.lib_look_ban = [x for x in dst.lib_look_ban if x not in keep]
    if "fx" in kinds:
        dst.lib_fx_lock = merge(dst.lib_fx_lock, src.lib_fx_lock)[:3] if not replace else list(src.lib_fx_lock or [])[:3]
        dst.lib_fx_fav = merge(dst.lib_fx_fav, src.lib_fx_fav)
        dst.lib_fx_ban = merge(dst.lib_fx_ban, src.lib_fx_ban)
        if replace or src.lib_fx_fav_only:
            dst.lib_fx_fav_only = bool(src.lib_fx_fav_only)
        keep = set(dst.lib_fx_fav or []) | set(dst.lib_fx_lock or [])
        dst.lib_fx_ban = [x for x in dst.lib_fx_ban if x not in keep]
        if dst.lib_fx_lock:
            dst.lib_effects = True
    if "music" in kinds:
        if replace or src.lib_music_lock:
            dst.lib_music_lock = src.lib_music_lock or ""
        sk = merge(dst.music.skip, src.music.skip)
        dst.music.skip = [x for x in sk if x.lower() != (dst.lib_music_lock or "").lower()]
    if "nat" in kinds and (replace or src.lib_nat_lock):
        dst.lib_nat_lock = int(src.lib_nat_lock or 0)
        if src.lib_nat_lock:
            for f_ in NAT_FLAGS:
                if hasattr(dst.render, f_):
                    setattr(dst.render, f_, bool(getattr(src.render, f_, False)))


def r_copy(body, st):
    frm = str(body.get("from") or "")
    src = _read(frm, st)
    if src is None:
        return {"ok": False, "error": "channel not found: " + frm}
    src = S.Project.from_json(src.to_json())
    kinds = {k for k in (body.get("parts") or list(WHAT)) if k in WHAT}
    replace = body.get("mode") == "replace"
    to = [c for c in (body.get("to") or []) if c and c != frm]
    made = ""
    if str(body.get("new_name") or "").strip():
        made = _new_channel(str(body["new_name"]), frm, st)
        if made and made not in to:
            to.append(made)
    if not to or not kinds:
        return {"ok": False, "error": "tick a channel and what to copy"}
    done = [ch for ch in to if _write(ch, st, lambda p_: _copy_into(p_, src, kinds, replace))]
    if "fx" in kinds:
        _fx_undelete(list(src.lib_fx_lock or []) + list(src.lib_fx_fav or []))
    st.save()
    st.log(f"style of {frm} copied to {', '.join(done)} ({', '.join(WHAT[k] for k in sorted(kinds))}, "
           f"{'replaced theirs' if replace else 'added to theirs'})")
    return {"ok": bool(done), "changed": done, "made": made, "open_lib": _open_lib(st), "presets": _presets()}


# ============================================================================ 5. 10-second preview
PV = {"busy": False, "ts": 0, "url": "", "label": "", "info": "", "error": "", "started": 0}


def r_preview(body, st):
    if PV["busy"]:
        return {"ok": False, "error": "a preview is being made - wait a few seconds"}
    ch = str(body.get("channel") or st.preset or "")
    kind = str(body.get("kind") or "style")
    iid = str(body.get("id") or "")
    secs = max(5.0, min(30.0, float(body.get("seconds") or 10)))
    p0 = _read(ch, st)
    if p0 is None:
        return {"ok": False, "error": "channel not found"}
    pr = S.Project.from_json(p0.to_json())
    ls = set_for(ch, str(body.get("set") or ""))
    if ls and kind == "style":
        pr = apply_set(pr, ls)
    if not S.Engine._footage_only(pr):
        return {"ok": False, "error": f"{ch} has no footage - the preview uses the channel's own footage"}
    label = {"look": "colour " + look_name(iid), "fx": "effect " + fx_name(iid),
             "nat": "natural touch", "style": "the whole style of " + ch}.get(kind, kind)
    PV.update(busy=True, error="", label=label, info="", started=time.time())
    threading.Thread(target=_pv_job, args=(st, ch, pr, kind, iid, list(body.get("flags") or []), secs), daemon=True).start()
    return {"ok": True, "label": label, "slow": bool(st.running)}


def _pv_job(st, ch, pr, kind, iid, flags, secs):
    try:
        peng = S.Engine(S.APP_DIR, log=lambda m: None, progress=lambda *a: None)
        peng.channel = ch or "default"
        pr.audio_files = []
        w, h = int(pr.render.width or 1920), int(pr.render.height or 1080)
        k_ = 1280.0 / max(w, h)                   # the preview is small: fast, also while a video is being made
        if k_ < 1:
            pr.render.width, pr.render.height = int(w * k_) // 2 * 2, int(h * k_) // 2 * 2
        if kind == "look" and iid:
            peng.force_look = iid
        elif kind == "fx" and iid:
            pr.lib_effects = True
            peng.force_fx = [iid]
        elif kind == "nat" and iid:
            pr.lib_nat_lock = int(iid)
            fl = _nat_flags(", ".join(flags)) if flags else set()
            if fl:
                for f_ in NAT_FLAGS:
                    if hasattr(pr.render, f_):
                        setattr(pr.render, f_, f_ in fl)
        files = S.Engine._footage_only(pr)
        key = "|".join(sorted(os.path.abspath(f) for f in files))
        try:
            c = peng.load_cursor().get(key) or {}
        except Exception:
            c = {}
        order = [f for f in (c.get("order") or sorted(files)) if os.path.exists(f)] or sorted(files)
        idx = int(c.get("index", 0) or 0)
        f = order[idx] if idx < len(order) else random.choice(order)
        start = float(c.get("offset", 0) or 0) if idx < len(order) else 0.0
        is_img = Path(f).suffix.lower() in S.IMAGE_EXT
        if not is_img:                              # where the next videos will be, a little after the cut point
            d = peng.duration(f)
            start = start + 30.0 if start + 30.0 + secs < d else max(0.0, random.uniform(0, max(0.0, d - secs - 1)))
        for old in S.CACHE_DIR.glob("style_preview_*.mp4"):
            try:
                old.unlink()
            except OSError:
                pass
        S.CACHE_DIR.mkdir(exist_ok=True)
        out = S.CACHE_DIR / f"style_preview_{int(time.time() * 1000)}.mp4"
        info = peng.make_exact_preview(pr, f, start, secs, str(out), seed=random.randrange(1 << 30))
        PV.update(ts=int(time.time() * 1000), url="/cache/" + out.name, info=info, error="")
    except Exception as e:
        PV.update(error=str(e)[:300])
        try:
            st.log(f"style preview failed: {e}")
        except Exception:
            pass
    finally:
        PV["busy"] = False


def r_preview_state(body, st):
    return dict(PV, ok=True, now=time.time())


# ============================================================================ 6. which style gets more views
# The channel's own sign-in from Auto Video Posting (data\tokens, made with youtube + yt-analytics.readonly).
# Videos are found by their length: a made video is exactly as long as its voice, to the second.
GAPI = {"oauth": os.environ.get("AMB_GAPI_OAUTH", "https://oauth2.googleapis.com"),
        "yt": os.environ.get("AMB_GAPI_YT", "https://www.googleapis.com"),
        "yta": os.environ.get("AMB_GAPI_YTA", "https://youtubeanalytics.googleapis.com")}
FINAL_AGE_DAYS = 9               # 7 days of numbers + 2 days for YouTube to finish counting
RES = {"busy": False, "msg": "", "error": ""}
_TOK = {}                        # token_id -> (access token, valid until)


def _avp_root() -> Path:
    env = os.environ.get("AMB_AVP_ROOT")
    if env:
        return Path(env)
    for base in (S.APP_DIR.parent, S.APP_DIR.parent.parent):
        p = base / "Auto Video Posting"
        if p.is_dir():
            return p
    return S.APP_DIR.parent / "Auto Video Posting"


def _avp_channels() -> list[dict]:
    """the YouTube channels signed in to Auto Video Posting: [{id, title, token_id, ok}] - no secrets read here"""
    root = _avp_root()
    db = root / "data" / "avp.sqlite"
    rows = []
    if db.exists():
        con = None
        try:
            con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
            rows = con.execute("SELECT id, title, token_id FROM channels").fetchall()
        except Exception:
            tmp = Path(tempfile.mkdtemp(prefix="amb_avp_"))
            try:                                      # open / locked by the running app: read a copy
                for suf in ("", "-wal"):
                    if Path(str(db) + suf).exists():
                        shutil.copy2(str(db) + suf, tmp / ("avp.sqlite" + suf))
                c2 = sqlite3.connect(str(tmp / "avp.sqlite"), timeout=5)
                rows = c2.execute("SELECT id, title, token_id FROM channels").fetchall()
                c2.close()
            except Exception:
                rows = []
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        finally:
            if con:
                con.close()
    out = []
    seen = set()
    for cid, title, tid in rows:
        if not cid or cid in seen:
            continue
        seen.add(cid)
        tf = _tok_path(tid or "")
        ok = False
        try:
            t = json.loads(tf.read_text(encoding="utf-8")) if tid and tf.exists() else {}
            ok = bool(t.get("refresh_token")) and not t.get("invalid") and \
                any("yt-analytics" in s for s in (t.get("scopes") or [])) if t else False
        except Exception:
            ok = False
        out.append({"id": cid, "title": title or cid, "token_id": tid or "", "ok": ok})
    return out


def _tok_path(token_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_.@" else "_" for c in token_id)
    return _avp_root() / "data" / "tokens" / (safe + ".json")


def _client() -> dict:
    c = json.loads((_avp_root() / "google_client.json").read_text(encoding="utf-8"))
    return c.get("installed") or c.get("web") or c


def _http(method, url, params=None, data=None, headers=None, timeout=40):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers=dict(headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        txt = ""
        try:
            txt = e.read().decode("utf-8", "replace")
            msg = (json.loads(txt).get("error") or {})
            txt = msg.get("message") if isinstance(msg, dict) else str(msg)
        except Exception:
            pass
        raise RuntimeError(f"YouTube {e.code}: {str(txt)[:200]}")


def _access(token_id: str) -> str:
    """a valid access token from the channel's own sign-in (refreshed in memory; the token file is only read)"""
    v = _TOK.get(token_id)
    if v and v[1] > time.time() + 60:
        return v[0]
    t = json.loads(_tok_path(token_id).read_text(encoding="utf-8"))
    if t.get("invalid") or not t.get("refresh_token"):
        raise RuntimeError("the sign-in of this channel ran out - Auto Video Posting → Channels → Reconnect")
    exp = float(t.get("obtained_at", 0)) + int(t.get("expires_in", 0) or 0)
    if t.get("access_token") and exp > time.time() + 120:
        _TOK[token_id] = (t["access_token"], exp)
        return t["access_token"]
    c = _client()
    j = _http("POST", GAPI["oauth"] + "/token", data={"client_id": c["client_id"], "client_secret": c["client_secret"],
                                                      "refresh_token": t["refresh_token"], "grant_type": "refresh_token"})
    if not j.get("access_token"):
        raise RuntimeError("Google did not give a new access token - Reconnect the channel in Auto Video Posting")
    _TOK[token_id] = (j["access_token"], time.time() + int(j.get("expires_in", 3600)))
    return j["access_token"]


def _yt(token_id, path, params):
    return _http("GET", GAPI["yt"] + "/youtube/v3/" + path, params=params,
                 headers={"Authorization": "Bearer " + _access(token_id), "Accept": "application/json"})


def _iso_secs(d: str) -> float:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", d or "")
    if not m:
        return 0.0
    dd, hh, mm, ss = (float(x or 0) for x in m.groups())
    return dd * 86400 + hh * 3600 + mm * 60 + ss


def _pdate(s: str):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def _links() -> dict:
    try:
        return json.loads((S.DATA_DIR / "style_links.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _res_file() -> Path:
    return S.DATA_DIR / "style_results.json"


def _res_load() -> dict:
    try:
        return json.loads(_res_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _res_save(d: dict) -> None:
    S.DATA_DIR.mkdir(exist_ok=True)
    tmp = _res_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _res_file())


def _made_videos(ch: str) -> list[dict]:
    """the made videos of one channel (history), newest first: one per output file"""
    out, seen = [], set()
    for r in reversed(S.read_history(100000)):
        if r.get("status") != "done" or (r.get("channel") or "") != ch or not r.get("length"):
            continue
        key = (r.get("output") or r.get("name") or "").lower()
        if key in seen:
            continue                              # made again: the newest one is the one on YouTube
        seen.add(key)
        out.append(r)
    return out


def _refresh(ch: str, yt_id: str):
    try:
        chans = {c["id"]: c for c in _avp_channels()}
        c = chans.get(yt_id)
        if not c:
            raise RuntimeError("this YouTube channel is not signed in to Auto Video Posting")
        tid = c["token_id"]
        made = _made_videos(ch)
        if not made:
            raise RuntimeError(f"no made videos of {ch} yet")
        oldest = min(float(r["t"]) for r in made)
        RES["msg"] = "reading the channel's uploads…"
        j = _yt(tid, "channels", {"part": "contentDetails", "id": yt_id})
        items = j.get("items") or []
        if not items:
            raise RuntimeError("YouTube did not find the channel")
        upl = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        vids, tok = [], ""
        for _ in range(20):                           # up to 1,000 newest uploads (1 unit per 50)
            pr = {"part": "contentDetails", "playlistId": upl, "maxResults": 50}
            if tok:
                pr["pageToken"] = tok
            j = _yt(tid, "playlistItems", pr)
            stop = False
            for it in j.get("items") or []:
                cd = it.get("contentDetails") or {}
                pub = _pdate(cd.get("videoPublishedAt") or "")
                if pub and pub.timestamp() < oldest - 2 * 86400:
                    stop = True
                    continue
                if cd.get("videoId"):
                    vids.append(cd["videoId"])
            tok = j.get("nextPageToken") or ""
            if stop or not tok:
                break
        RES["msg"] = f"{len(vids)} upload(s) - matching them with the made videos…"
        info = {}
        for k in range(0, len(vids), 50):
            j = _yt(tid, "videos", {"part": "contentDetails,snippet,statistics,status", "id": ",".join(vids[k:k + 50])})
            for v in j.get("items") or []:
                pub = _pdate((v.get("status") or {}).get("publishAt") or (v.get("snippet") or {}).get("publishedAt") or "")
                info[v["id"]] = {"secs": _iso_secs((v.get("contentDetails") or {}).get("duration")),
                                 "title": (v.get("snippet") or {}).get("title", ""), "pub": pub.isoformat() if pub else "",
                                 "views": int((v.get("statistics") or {}).get("viewCount") or 0),
                                 "public": (v.get("status") or {}).get("privacyStatus") == "public"}
        # match: same length (±2 s), uploaded after it was made; the closest length wins
        free = dict(info)
        pairs = []
        for r in made:
            L, t_made = float(r["length"]), float(r["t"])
            best = None
            for vid, v in free.items():
                pub = _pdate(v["pub"])
                if not v["secs"] or abs(v["secs"] - L) > 2.0 or (pub and pub.timestamp() < t_made - 3600):
                    continue
                score = abs(v["secs"] - L) + (pub.timestamp() - t_made) / 86400 / 365 if pub else abs(v["secs"] - L)
                if best is None or score < best[0]:
                    best = (score, vid)
            if best:
                pairs.append((r, best[1]))
                free.pop(best[1], None)
        all_res = _res_load()
        old = {v["yt"]: v for v in ((all_res.get(ch) or {}).get("videos") or [])}
        now = datetime.now(timezone.utc)
        out = []
        for n_, (r, vid) in enumerate(pairs):
            v = info[vid]
            pub = _pdate(v["pub"])
            age = (now - pub).total_seconds() / 86400 if pub else 0
            row = {"yt": vid, "title": v["title"], "pub": v["pub"], "views": v["views"], "public": v["public"],
                   "age": round(age, 1), "made": r["t"], "name": r.get("name", ""), "recipe": _style_keys(r.get("recipe") or {})}
            o = old.get(vid) or {}
            if o.get("final"):                         # numbers of the first 7 days never change - read once
                row.update({k: o[k] for k in ("views7", "pct", "avd", "subs", "final") if k in o})
            elif age >= FINAL_AGE_DAYS and pub:
                RES["msg"] = f"first-7-day numbers {n_ + 1}/{len(pairs)}…"
                d0 = pub.date()
                try:
                    j = _http("GET", GAPI["yta"] + "/v2/reports", params={
                        "ids": "channel==MINE", "startDate": d0.isoformat(), "endDate": (d0 + timedelta(days=6)).isoformat(),
                        "metrics": "views,averageViewPercentage,averageViewDuration,subscribersGained",
                        "filters": "video==" + vid}, headers={"Authorization": "Bearer " + _access(tid)})
                    cols = [h["name"] for h in j.get("columnHeaders") or []]
                    vals = dict(zip(cols, (j.get("rows") or [[0] * len(cols)])[0]))
                    row.update(views7=int(vals.get("views") or 0), pct=round(float(vals.get("averageViewPercentage") or 0), 1),
                               avd=int(float(vals.get("averageViewDuration") or 0)), subs=int(vals.get("subscribersGained") or 0),
                               final=True)
                except Exception as e:
                    row["err"] = str(e)[:160]
            out.append(row)
        all_res[ch] = {"yt": yt_id, "yt_title": c["title"], "updated": time.time(), "videos": out,
                       "uploads": len(vids), "made": len(made)}
        _res_save(all_res)
        RES.update(msg="", error="")
        S.STATE.log(f"which style works ({ch}): {len(out)} of {len(made)} made video(s) found on YouTube "
                    f"({sum(1 for x in out if x.get('final'))} with first-7-day numbers)")
    except Exception as e:
        RES.update(msg="", error=str(e)[:300])
    finally:
        RES["busy"] = False


def _style_keys(rc: dict) -> dict:
    """the parts of a video that can be compared: colour, effects, first music track, natural touch"""
    out = {}
    lu = [x for x in rc.get("look_used") or [] if isinstance(x, dict) and x.get("id")]
    if lu:
        out["look"] = [[lu[0]["id"], lu[0].get("name") or rc.get("colour") or lu[0]["id"]]]
    elif rc.get("colour"):
        nm = _strip_pct(str(rc["colour"]))
        out["look"] = [["name:" + nm, nm]]
    fu = [x for x in rc.get("fx_used") or [] if isinstance(x, dict) and x.get("id")]
    if fu:
        out["fx"] = [[x["id"], x.get("name") or x["id"]] for x in fu]
    elif rc.get("effects"):
        out["fx"] = [["name:" + _strip_pct(str(e)), _strip_pct(str(e))] for e in rc["effects"] if not str(e).startswith("none")]
    if rc.get("music"):
        m = os.path.basename(str(rc["music"][0]))
        out["music"] = [[m, m]]
    if rc.get("natural"):
        parts = sorted({re.sub(r"\s*\d+%$", "", p.strip()) for p in str(rc["natural"]).split(",") if p.strip()})
        out["nat"] = [[str(rc.get("nat_seed") or ""), ", ".join(parts)]]
    return out


def _strip_pct(name: str) -> str:
    """'Facebook reels: x 00268 86% (warm)' -> 'Facebook reels: x 00268' (older videos: the name is all we know)"""
    return re.sub(r"\s+\d+%(\s*\([^)]*\))?\s*$", "", name).strip() or name


def _summary(d: dict) -> dict:
    vids = [v for v in d.get("videos") or [] if v.get("final")]
    if not vids:
        return {"n": 0, "groups": {}}
    avg_v = sum(v["views7"] for v in vids) / len(vids)
    avg_p = sum(v.get("pct", 0) for v in vids) / len(vids)
    groups = {}
    for kind in ("look", "fx", "music", "nat"):
        g = {}
        for v in vids:
            for key, name in (v.get("recipe") or {}).get(kind) or []:
                gk = name if kind == "nat" else key        # natural touch: the same parts = the same touch
                e = g.setdefault(gk, {"id": key, "name": name, "views": [], "pct": [], "yt": []})
                e["views"].append(v["views7"]); e["pct"].append(v.get("pct", 0)); e["yt"].append(v["yt"])
                if kind == "nat" and key:
                    e["id"] = key                           # the newest seed of these parts
        rows = []
        for e in g.values():
            n = len(e["views"])
            av = sum(e["views"]) / n
            rows.append({"id": e["id"], "name": e["name"], "n": n, "views7": round(av), "pct": round(sum(e["pct"]) / n, 1),
                         "vs": round((av / avg_v - 1) * 100) if avg_v else 0, "yt": e["yt"][:5],
                         "can": not str(e["id"]).startswith("name:") and bool(e["id"])})
        rows.sort(key=lambda x: (-(x["n"] >= 2), -x["vs"], -x["n"]))
        groups[kind] = rows
    return {"n": len(vids), "avg_views7": round(avg_v), "avg_pct": round(avg_p, 1), "groups": groups}


def r_yt_channels(body, st):
    root = _avp_root()
    return {"ok": True, "avp": root.is_dir(), "channels": [{k: c[k] for k in ("id", "title", "ok")} for c in _avp_channels()],
            "links": _links()}


def r_link(body, st):
    ch, yt = str(body.get("channel") or ""), str(body.get("yt") or "")
    d = _links()
    if yt:
        d[ch] = yt
    else:
        d.pop(ch, None)
    S.DATA_DIR.mkdir(exist_ok=True)
    (S.DATA_DIR / "style_links.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
    return {"ok": True, "links": d}


def r_results(body, st):
    ch = str(body.get("channel") or st.preset or "")
    links = _links()
    yt = links.get(ch, "")
    if not yt:                                        # one signed-in channel with the same name -> linked by itself
        chans = _avp_channels()
        same = [c for c in chans if c["title"].strip().lower() == ch.strip().lower()]
        if len(same) == 1:
            yt = same[0]["id"]
            r_link({"channel": ch, "yt": yt}, st)
    d = (_res_load().get(ch) or {})
    if d and d.get("yt") != yt:
        d = {}
    stale = not d or time.time() - float(d.get("updated", 0)) > 12 * 3600
    if yt and (body.get("refresh") or (stale and body.get("auto"))) and not RES["busy"]:
        RES.update(busy=True, msg="starting…", error="")
        threading.Thread(target=_refresh, args=(ch, yt), daemon=True).start()
    vids = sorted(d.get("videos") or [], key=lambda v: -(v.get("views7") or -1))
    return {"ok": True, "channel": ch, "yt": yt, "busy": RES["busy"], "msg": RES["msg"], "error": RES["error"],
            "updated": d.get("updated", 0), "yt_title": d.get("yt_title", ""), "made": d.get("made", len(_made_videos(ch))),
            "found": len(vids), "videos": vids[:60], "summary": _summary(d), "final_age": FINAL_AGE_DAYS,
            "channels": _presets()}


# ============================================================================ 🎨 Look sets (Arjun, 11 Nov 2026 evening)
# A look set = colours + effects HE picked, under a name.  A channel (or one Old-videos batch) that uses a set gets
# ONLY those: every video one colour of the set and its effects from the set, the least used first, so 10 picked
# = all 10 come in turn before one comes again.  data\looksets.json, data\lookset_use.json (channel -> set).
def _sets_file() -> Path:
    return S.DATA_DIR / "looksets.json"


def _sets() -> dict:
    try:
        d = json.loads(_sets_file().read_text(encoding="utf-8"))
        return d if isinstance(d.get("sets"), dict) else {"sets": {}}
    except Exception:
        return {"sets": {}}


def _sets_save(d: dict) -> None:
    S.DATA_DIR.mkdir(exist_ok=True)
    tmp = _sets_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _sets_file())


def _uses() -> dict:
    try:
        return json.loads((S.DATA_DIR / "lookset_use.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _uses_save(d: dict) -> None:
    S.DATA_DIR.mkdir(exist_ok=True)
    (S.DATA_DIR / "lookset_use.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def set_for(channel: str, explicit: str = "") -> dict | None:
    """the look set a video uses: the one picked for this batch, else the channel's ('' = none)"""
    name = explicit or _uses().get(channel or "", "")
    if not name:
        return None
    st_ = _sets()["sets"].get(name)
    return dict(st_, name=name) if st_ else None


def apply_set(p, ls: dict, log=lambda m: None):
    """the channel copy for one video: colours and effects ONLY from the set (others: the channel's own rules)"""
    if not ls:
        return p
    p = S.Project.from_json(p.to_json())
    looks = [x for x in ls.get("looks") or [] if x]
    fx = [x for x in ls.get("fx") or [] if x]
    if looks:
        p.lib_look_fav = list(dict.fromkeys(looks))
        p.lib_look_fav_only = True
        p.lib_look_lock = ""
        p.lib_look_ban = [x for x in p.lib_look_ban or [] if x not in set(looks)]
    if fx:
        p.lib_fx_fav = list(dict.fromkeys(fx))
        p.lib_fx_fav_only = True
        p.lib_fx_lock = []
        p.lib_effects = True
        p.lib_fx_ban = [x for x in p.lib_fx_ban or [] if x not in set(fx)]
        try:
            n = int(ls.get("fx_count") or 0)
            if 1 <= n <= 3:
                p.lib_effect_count = n
        except (TypeError, ValueError):
            pass
    log(f"🎨 look set '{ls.get('name', '')}': only its {len(looks)} colour(s) and {len(fx)} effect(s), in turn")
    return p


def _set_view(name: str, d: dict) -> dict:
    return {"name": name, "fx_count": int(d.get("fx_count") or 2),
            "looks": [{"id": x, "name": look_name(x)} for x in d.get("looks") or []],
            "fx": [{"id": x, "name": fx_name(x)} for x in d.get("fx") or []],
            "channels": sorted(c for c, n in _uses().items() if n == name)}


def r_sets(body, st):
    d = _sets()["sets"]
    return {"ok": True, "sets": [_set_view(n, d[n]) for n in sorted(d, key=str.lower)], "uses": _uses(), "channels": _presets()}


def _clean_name(nm: str) -> str:
    return re.sub(r"[\\/:*?\"<>|]+", " ", str(nm or "")).strip()[:60]


def r_set_save(body, st):
    """create / rename / change a set: {name, old_name?, looks?, fx?, fx_count?}"""
    name = _clean_name(body.get("name"))
    if not name:
        return {"ok": False, "error": "give the set a name"}
    d = _sets()
    old = _clean_name(body.get("old_name") or "")
    cur = d["sets"].pop(old, None) if old and old != name else d["sets"].get(name)
    if old and old != name and name in d["sets"]:
        return {"ok": False, "error": f"a set called '{name}' is there already"}
    cur = dict(cur or {"looks": [], "fx": [], "fx_count": 2})
    for k in ("looks", "fx"):
        if isinstance(body.get(k), list):
            cur[k] = list(dict.fromkeys(str(x) for x in body[k] if x))
    if body.get("fx_count") is not None:
        try:
            cur["fx_count"] = max(1, min(3, int(body["fx_count"])))
        except (TypeError, ValueError):
            pass
    cur["t"] = time.time()
    d["sets"][name] = cur
    _sets_save(d)
    if old and old != name:
        u = _uses()
        _uses_save({c: (name if n == old else n) for c, n in u.items()})
    return {"ok": True, "set": _set_view(name, cur)}


def r_set_add(body, st):
    """add colours / effects to a set (made when new): {name, kind: look|fx, ids}"""
    name, kind = _clean_name(body.get("name")), str(body.get("kind") or "")
    ids = [str(x) for x in (body.get("ids") or []) if x]
    if not name or kind not in ("look", "fx") or not ids:
        return {"ok": False, "error": "bad request"}
    d = _sets()
    cur = d["sets"].setdefault(name, {"looks": [], "fx": [], "fx_count": 2})
    k = "looks" if kind == "look" else "fx"
    before = len(cur.get(k) or [])
    cur[k] = list(dict.fromkeys(list(cur.get(k) or []) + ids))
    cur["t"] = time.time()
    _sets_save(d)
    st.log(f"🎨 look set '{name}': +{len(cur[k]) - before} {'colour' if kind == 'look' else 'effect'}(s)")
    return {"ok": True, "set": _set_view(name, cur), "added": len(cur[k]) - before}


def r_set_remove(body, st):
    name, kind, iid = _clean_name(body.get("name")), str(body.get("kind") or ""), str(body.get("id") or "")
    d = _sets()
    cur = d["sets"].get(name)
    if not cur or kind not in ("look", "fx"):
        return {"ok": False, "error": "not found"}
    k = "looks" if kind == "look" else "fx"
    cur[k] = [x for x in cur.get(k) or [] if x != iid]
    _sets_save(d)
    return {"ok": True, "set": _set_view(name, cur)}


def r_set_delete(body, st):
    name = _clean_name(body.get("name"))
    d = _sets()
    if d["sets"].pop(name, None) is None:
        return {"ok": False, "error": "not found"}
    _sets_save(d)
    _uses_save({c: n for c, n in _uses().items() if n != name})
    st.log(f"🎨 look set '{name}' deleted")
    return {"ok": True}


def r_set_use(body, st):
    """{channels: {name: true/false}, set} or {channel, set} - '' = the channel uses no set"""
    name = _clean_name(body.get("set") or "")
    if name and name not in _sets()["sets"]:
        return {"ok": False, "error": "no such set"}
    want = dict(body.get("channels") or {})
    if body.get("channel"):
        want[str(body["channel"])] = True
    u = _uses()
    for ch, on in want.items():
        if on and name:
            u[ch] = name
        elif u.get(ch) == name or (on and not name):
            u.pop(ch, None)
    _uses_save(u)
    st.log(f"🎨 look set '{name or '-'}': " + ", ".join(c for c, on in want.items() if on))
    return {"ok": True, "uses": u}


def r_catalog(body, st):
    """everything that can go into a set: kind look (library / Facebook / Filmora / CapCut / recipes) or fx"""
    kind, q, grp = str(body.get("kind") or "look"), str(body.get("q") or "").strip().lower(), str(body.get("group") or "")
    items = []
    if kind == "look":
        try:
            for lk in S.looklib.looks():
                items.append({"id": lk["id"], "name": lk.get("name") or S.looklib.name_of(lk["id"]), "group": "Colour library"})
        except Exception:
            pass
        try:
            for p_, nm in __import__("engine").shared_filter_luts(S.APP_DIR):
                g = Path(p_).parent.name.lower()
                if g == "bw":
                    continue
                items.append({"id": "lut:" + p_, "name": nm, "group": {"filmora": "Filmora looks", "capcut": "CapCut looks"}.get(g, g.title() + " looks")})
        except Exception:
            pass
        try:
            import lookbank
            for lk in lookbank.load(S.APP_DIR):
                items.append({"id": "lut:bank:" + lk["id"], "name": "Facebook: " + lk["id"].replace("_", " "), "group": "Facebook looks",
                              "dark": bool(lk.get("dark"))})
        except Exception:
            pass
        try:
            for r in (st.engine._recipes() or {}).get("recipes", []):
                items.append({"id": "rec:" + r["id"], "name": f"Filmora recipe {r['id']}: " + " + ".join(r.get("layers", [])), "group": "Filmora recipes"})
        except Exception:
            pass
    else:
        try:
            gone = set()
            try:
                gone = set(json.loads((S.APP_DIR / "data" / "fx_deleted.json").read_text(encoding="utf-8")).get("ids", []))
            except Exception:
                pass
            for e in S.fxlib.effects():
                if e["id"] in gone:
                    continue
                items.append({"id": e["id"], "name": S.fxlib.name_of(e["id"]), "group": e.get("style", "")})
            for sp, nm in __import__("engine").shared_effect_clips(S.APP_DIR):
                items.append({"id": "own:" + sp, "name": "Filmora clip: " + nm, "group": "Filmora / CapCut clips"})
        except Exception:
            pass
    groups = sorted({i["group"] for i in items})
    if grp:
        items = [i for i in items if i["group"] == grp]
    if q:
        words = q.split()
        items = [i for i in items if all(w in (i["name"] + " " + i["group"]).lower() for w in words)]
    return {"ok": True, "items": items[:400], "total": len(items), "groups": groups}


ROUTES = {
    "/api/style/sets": r_sets,
    "/api/style/set_save": r_set_save,
    "/api/style/set_add": r_set_add,
    "/api/style/set_remove": r_set_remove,
    "/api/style/set_delete": r_set_delete,
    "/api/style/set_use": r_set_use,
    "/api/style/catalog": r_catalog,
    "/api/style/video": r_video,
    "/api/style/keep_video": r_keep_video,
    "/api/style/get": r_get,
    "/api/style/remove": r_remove,
    "/api/style/clear": r_clear,
    "/api/style/copy": r_copy,
    "/api/style/only": r_only,
    "/api/style/preview": r_preview,
    "/api/style/preview_state": r_preview_state,
    "/api/style/yt_channels": r_yt_channels,
    "/api/style/link": r_link,
    "/api/style/results": r_results,
}
