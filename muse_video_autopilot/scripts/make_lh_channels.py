"""v6.7 (30 Dec 2026, Arjun): one Muse style per Louise Hay channel, moved over from Arjun Software
(Ambient presets + Studio templates). Every channel is built on lh_ambient (same footage rules, inserts, bans)
but gets its OWN fonts, highlight colours, caption place, pace, effects and logo, so no two channels look alike.

    python3 scripts/make_lh_channels.py          # rewrites styles/<channel>.json
"""
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lh_looks as L  # noqa: E402

STYLES = HERE.parent / "styles"
EN, HI = L.FONTS_EN, L.FONTS_HI

DARK = ["dark_moody", "faded_matte", "night_blue", "dusk_brown", "grey_calm", "deep_teal_dark", "smoky_rose",
        "low_key_warm", "olive_film"]

# from Arjun Software: Ambient preset + Studio template of each channel (read from his PC 30 Dec 2026)
CHANNELS = {
    "ipa_300": dict(tints=[(255, 236, 190), (255, 246, 222), (255, 226, 170)],   # soft gold / cream
        label="Inner Peace Awakening (300 wala) - English, 4h sleep",
        was="Ambient '300 wala' + Studio 1970cf11", lang="en", logo="ipa_300.png",
        fonts=[EN[0], EN[1], EN[5]], colours=["#FFE500", "#00E5FF", "#FF9F1C", "#C08BFF", "#2BFF88", "#FF3EA5"],
        positions=("center", "bottom"), pace=dict(target=7.0, min=4.0, max_plain=12.0),
        overlays=["petals", "snow", "flow", "bokeh", "sparkle", "pollen"], overlay_strength=[0.85, 1.0],
        texture_vignette=0.5, grades=None),
    "hays_healing": dict(tints=[(255, 206, 222), (255, 222, 232), (246, 196, 214)],   # rose pink
        label="Hay's Healing - English", was="Ambient 'Hay's Healing' + Studio ab7ae8eb", lang="en", logo="hays_healing.png",
        fonts=[EN[3], EN[6], EN[10]], colours=["#A6FF00", "#FFC300", "#4FC3FF", "#FF5A4D", "#FFE500", "#C08BFF"],
        positions=("bottom",), pace=dict(target=6.0, min=3.5, max_plain=11.0),
        overlays=["petals", "flow", "bokeh", "pollen", "sparkle"], overlay_strength=[0.8, 1.0],
        texture_vignette=0.5, grades=None),
    "hays_mind": dict(tints=[(200, 236, 255), (214, 246, 255), (190, 226, 250)],   # ice blue
        label="Hay's Mind (LH-06) - English POV", was="Ambient 'only for hay's mind' + Studio 70525552", lang="en", logo=None,
        fonts=[EN[2], EN[4], EN[7]], colours=["#FF3EA5", "#00E5FF", "#FFE500", "#2BFF88", "#FF9F1C", "#4FC3FF"],
        positions=("center",), pace=dict(target=5.0, min=2.8, max_plain=9.0),
        overlays=["flow", "bokeh", "sparkle", "snow", "petals"], overlay_strength=[0.85, 1.0],
        texture_vignette=0.5, grades=None),
    "safe_nights": dict(tints=[(218, 208, 255), (204, 214, 255), (232, 224, 255)],   # moonlight lavender
        label="Hay's Safe Nights (LH-05) - English, 4h sleep", was="Ambient 'Hay's Safe Nights' + Studio 1924390a", lang="en",
        logo=None, fonts=[EN[9], EN[11], EN[13]], colours=["#FFC300", "#C08BFF", "#4FC3FF", "#FF9F1C", "#A6FF00"],
        positions=("bottom",), pace=dict(target=8.5, min=5.0, max_plain=14.0),
        overlays=["snow", "bokeh", "sparkle", "pollen"], overlay_strength=[0.55, 0.75],   # his Safe Nights rule: lighter fx
        texture_vignette=0.25,
        grades=["dark_moody", "night_blue", "deep_teal_dark", "low_key_warm", "dusk_brown", "smoky_rose", "grey_calm",
                "faded_matte", "olive_film", "lavender", "sky_blue", "ice_cool", "teal_cool", "honey_film", "golden_warm"]),
    "sacred_wisdom": dict(tints=[(255, 214, 160), (255, 200, 140), (255, 228, 186)],   # warm amber
        label="Sacred Wisdom - English", was="Ambient 'After Back' + Studio 4d71515b", lang="en", logo="sacred_wisdom.png",
        fonts=[EN[8], EN[12], EN[14]], colours=["#FFE500", "#FF5A4D", "#2BFF88", "#00E5FF", "#FF3EA5", "#FFC300"],
        positions=("center", "bottom"), pace=dict(target=5.5, min=3.0, max_plain=10.0),
        overlays=["petals", "snow", "flow", "bokeh", "sparkle", "pollen"], overlay_strength=[0.85, 1.0],
        texture_vignette=0.5, grades=None),
    "lh_hindi_1": dict(tints=[(255, 210, 170), (255, 196, 150), (255, 224, 190)],   # saffron peach
        label="LH Hindi 1 - Louise Hay Hindi", was="Ambient 'lh hindi 1' + Studio d4e09161", lang="hi", logo=None,
        fonts=[HI[0], HI[1], HI[2], HI[3]], colours=["#FFE500", "#2BFF88", "#FF9F1C", "#00E5FF", "#FF3EA5"],
        positions=("bottom",), pace=dict(target=5.2, min=2.8, max_plain=9.0),
        overlays=["petals", "flow", "bokeh", "pollen"], overlay_strength=[0.8, 0.95],
        texture_vignette=0.25, grades=None),
    "lh_hindi_2": dict(tints=[(210, 255, 226), (226, 255, 236), (196, 246, 216)],   # mint
        label="LH Hindi 2 - Man Ki Shakti", was="Ambient 'lh hindi 2' + Studio 6079d561", lang="hi", logo=None,
        fonts=[HI[4], HI[5], HI[6], HI[7], HI[8]], colours=["#A6FF00", "#FFC300", "#4FC3FF", "#C08BFF", "#FF5A4D"],
        positions=("center",), pace=dict(target=6.5, min=3.5, max_plain=11.0),
        overlays=["snow", "sparkle", "bokeh", "flow"], overlay_strength=[0.8, 0.95],
        texture_vignette=0.35, grades=None),
}


def build(cid, c, base, seed):
    s = copy.deepcopy(base)
    s["name"], s["label"] = cid, c["label"]
    s["description"] = (f"{c['label']}. Moved from Arjun Software ({c['was']}). Built on lh_ambient: calm nature from the "
                        f"Clip Library, meditation + flower inserts, no people/vehicles/AI. White captions, only the spoken "
                        f"word in colour; font, colour, grade and effect change every video. Effects max 15% opacity.")
    s["channel"] = {"id": cid, "lang": c["lang"], "logo": f"assets/logos/{c['logo']}" if c["logo"] else None, "was": c["was"]}
    s["pace"] = {"min_shot_s": c["pace"]["min"], "max_shot_s": c["pace"]["max_plain"]}
    s["pace_override"] = dict(c["pace"])
    v = s["variety"]
    v["grades"] = L.grades(c["grades"])
    v["texture"] = [{"name": n, "grain": g, "vignette": round(c["texture_vignette"] * k, 2)}
                    for n, g, k in (("clean", 0, 0.6), ("light", 2, 0.8), ("soft_edge", 1, 1.0))]
    v["overlays"] = [{"name": o} for o in c["overlays"]]
    v["overlay_strength"] = c["overlay_strength"]
    s["overlay_tints"] = [list(t) for t in c["tints"]]
    v["caption_sets"] = L.caption_sets(c["fonts"], c["colours"], c["positions"], seed=seed, tag=cid.upper()[:3], lang=c["lang"])
    v["grade_jitter"] = {"rgb": 0.035, "saturation": 0.08, "brightness": 0.02}
    return s


def main():
    base = json.loads((STYLES / "lh_ambient.json").read_text())
    for k, (cid, c) in enumerate(CHANNELS.items(), 1):
        s = build(cid, c, base, seed=100 + k)
        (STYLES / f"{cid}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))
        v = s["variety"]
        print(f"{cid:14s} fonts={len(c['fonts'])} colours={len(c['colours'])} caption_sets={len(v['caption_sets'])} "
              f"grades={len(v['grades'])} overlays={len(v['overlays'])} pace={c['pace']}")


if __name__ == "__main__":
    main()
