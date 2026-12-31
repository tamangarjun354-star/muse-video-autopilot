"""v8.2 (Arjun 31 Dec 2026): his REAL caption styles from Arjun Caption Maker (caption_rotation.json, 262 styles of
300 wala, Hay's Safe Nights, Hill 1/2/3, Hill English 1, LH Hindi 1/2) -> one shared pool per language for Muse.

Every kind he uses is kept: plain white (no highlight), full yellow / green / any colour text, spoken word in colour,
underlined key word, dark box, top / center / bottom, upper case, 2-4 words, fade / pop.

    python3 scripts/import_caption_rotation.py <caption_rotation.json> <Caption Maker fonts folder>

writes assets/caption_pool/en.json + hi.json and copies the fonts into assets/fonts/cm/.
"""
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
FONTS = SKILL / "assets" / "fonts"
CM = FONTS / "cm"
OUT = SKILL / "assets" / "caption_pool"
# families whose file can't be read from his PC (hard links) -> the nearest face already in the skill
SUBST = {"noto sans devanagari": "Mukta-ExtraBold.ttf", "lexend": "Lexend.ttf", "alumni sans": "Oswald.ttf",
         "big shoulders": "Oswald.ttf", "catamaran": "Montserrat.ttf", "chivo": "Montserrat.ttf",
         "dm sans": "Poppins-Black.ttf", "figtree": "Montserrat.ttf", "jost": "Montserrat.ttf"}
EN_CHANNELS = {"300 wala", "Hill English 1 - Hills Evening Study", "Hay's Safe Nights"}   # the rest are Hindi
HI_TEST, EN_TEST = "मन की शक्ति", "The quiet mind"


def norm(x):
    return re.sub(r"[^a-z0-9]", "", x.lower())


def covers(path, text):
    from fontTools.ttLib import TTFont
    try:
        cmap = TTFont(str(path), lazy=True).getBestCmap() or {}
    except Exception:
        return False
    return all(ord(ch) in cmap for ch in text if not ch.isspace())


def font_index(folder):
    idx = {}
    for f in Path(folder).rglob("*.tt[fc]"):
        stem = re.sub(r"^_G\d+_", "", f.stem)
        fam, _, var = stem.partition("-")
        idx.setdefault(norm(fam), {})[var or "Regular"] = f
    return idx


def pick_file(fam, bold, idx):
    if fam.lower() in SUBST:
        return FONTS / SUBST[fam.lower()]
    words = fam.split()
    want_last = words[-1] if words[-1] in ("ExtraBold", "Black", "Bold", "SemiBold") else None
    vs = idx.get(norm(fam)) or (idx.get(norm(" ".join(words[:-1]))) if want_last else None) or {}
    order = ([want_last] if want_last else []) + (["Bold", "ExtraBold", "Black", "Heavy", "SemiBold", "Regular"] if bold
                                                  else ["Regular", "Medium", "Bold"])
    for w in order:
        if w in vs and vs[w].exists():
            return vs[w]
    return next((p for p in vs.values() if p.exists()), None)


def convert(s, fontfile, chan, name):
    """keep his style exactly (caption_engine.py fields); add the font file and a kind label"""
    text = (s.get("text") or "#FFFFFF").upper()
    hi_on = bool(s.get("hi_on", True))
    kind = ("plain" if not hi_on and text == "#FFFFFF" else "full_colour" if text != "#FFFFFF" else "highlight")
    if s.get("back"):
        kind += "+box"
    if s.get("emph_ul"):
        kind += "+underline"
    keep = ("size", "pos", "margin", "margin_h", "box_w", "text", "hi", "hi_on", "hi_colors", "outline", "outline_w",
            "shadow", "shadow_color", "shadow_opacity", "back", "box_pad", "bold", "italic", "case", "upper", "words",
            "spacing", "anim", "hi_scale", "emph_ul")
    out = {k: s.get(k) for k in keep if k in s}
    out.update(cm=True, name=f"CM:{chan}:{name}", kind=kind, from_channel=chan, font_family=s.get("font"),
               font=f"cm/{fontfile.name}" if fontfile.parent == CM else fontfile.name)
    return out


def main():
    rot = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    idx = font_index(sys.argv[2])
    CM.mkdir(parents=True, exist_ok=True)
    pools, skipped = {"en": [], "hi": []}, []
    for chan, v in rot.items():
        for name, s in (v.get("styles") or {}).items():
            src = pick_file(s["font"], s.get("bold"), idx)
            if not src:
                skipped.append(f"{chan}/{name}: no font {s['font']}")
                continue
            if src.parent != FONTS:
                dst = CM / src.name
                if not dst.exists():
                    shutil.copy2(src, dst)
                src = dst
            # "jati xa sabai": a style goes into EVERY language pool whose letters its font has
            langs = [lg for lg, t in (("en", EN_TEST), ("hi", HI_TEST)) if covers(src, t)]
            if not langs:
                skipped.append(f"{chan}/{name}: {src.name} has neither English nor Hindi letters")
                continue
            for lg in langs:
                pools[lg].append(convert(s, src, chan, name))
    OUT.mkdir(parents=True, exist_ok=True)
    for lang, p in pools.items():
        (OUT / f"{lang}.json").write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding="utf-8")
    kinds = {lang: {} for lang in pools}
    for lang, p in pools.items():
        for c in p:
            kinds[lang][c["kind"]] = kinds[lang].get(c["kind"], 0) + 1
    print(json.dumps({"en": len(pools["en"]), "hi": len(pools["hi"]), "kinds": kinds, "skipped": skipped,
                      "fonts_copied": len(list(CM.glob("*")))}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
