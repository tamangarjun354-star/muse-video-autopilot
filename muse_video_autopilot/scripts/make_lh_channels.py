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
import amb_bridge as A  # noqa: E402
sys.path.insert(0, str(HERE))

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


# v6.8: each channel owns one of amb_bridge.SLOTS (100): its Ambient effects and colour looks belong to it alone.
# New channels take the next free slot; never reuse a slot.
SLOT = {"ipa_300": 0, "hays_healing": 1, "hays_mind": 2, "safe_nights": 3, "sacred_wisdom": 4, "lh_hindi_1": 5, "lh_hindi_2": 6}
# from his Ambient presets (render.fx_strength = effect peak opacity, effect_mix = effects per video, vignette)
AMB = {"ipa_300": (0.55, 2, 0.5), "hays_healing": (0.55, 2, 0.5), "hays_mind": (0.55, 2, 0.5), "safe_nights": (0.10, 1, 0.25),
       "sacred_wisdom": (0.55, 2, 0.5), "lh_hindi_1": (0.26, 2, 0.25), "lh_hindi_2": (0.26, 2, 0.35)}
BRIGHT_FAMS = [f for f in A.looklib.TONES if f not in ("Sepia", "Noir Soft", "Vintage Film")]   # bright + some dull / dark
NIGHT_FAMS = A.looklib.DARK_FAMILIES + ["Lavender", "Blue Shadows", "Film"]
# the Ambient colour layer (tint_colors): every channel its own six colours
TINTS = {"ipa_300": ["#FFC24D", "#FF7A3B", "#2FC7C7", "#B56BFF", "#FF3B3B", "#36D97A"],
         "hays_healing": ["#FF8FB1", "#FFD166", "#06D6A0", "#118AB2", "#EF476F", "#F4A261"],
         "hays_mind": ["#4CC9F0", "#F72585", "#B8F2E6", "#FFB703", "#8338EC", "#FB8500"],
         "safe_nights": ["#5E60CE", "#4EA8DE", "#7400B8", "#48BFE3", "#6930C3", "#56CFE1"],
         "sacred_wisdom": ["#E9C46A", "#E76F51", "#2A9D8F", "#F4A261", "#C77DFF", "#90BE6D"],
         "lh_hindi_1": ["#FF9F1C", "#FFBF69", "#CBF3F0", "#2EC4B6", "#FF6B6B", "#FFD93D"],
         "lh_hindi_2": ["#80ED99", "#57CC99", "#C7F9CC", "#FFD6A5", "#A0C4FF", "#BDB2FF"]}
# text cards (list / count / hook): fonts, accent and mark per channel
CARD_EN = {
    "ipa_300": dict(title=[["Oswald.ttf", "Bold"], ["Teko.ttf", "SemiBold"]], serif=[["InstrumentSerif-Regular.ttf", None]],
                    body=[["Montserrat.ttf", "SemiBold"]], accent=["#C9A55C", "#E2C17A"], mark=["square", "diamond"]),
    "hays_healing": dict(title=[["BebasNeue-Regular.ttf", None]], serif=[["PlayfairDisplay.ttf", None], ["PlayfairDisplay-Italic.ttf", None]],
                         body=[["Nunito.ttf", "Bold"]], accent=["#E8A0B4", "#F2C6A0"], mark=["dot", "ring"]),
    "hays_mind": dict(title=[["Anton-Regular.ttf", None]], serif=[["DMSerifDisplay-Regular.ttf", None]],
                      body=[["Rubik.ttf", "Medium"]], accent=["#8FD3F4", "#B5E48C"], mark=["dash", "square"]),
    "safe_nights": dict(title=[["RobotoCondensed-ExtraBold.ttf", None]], serif=[["CormorantGaramond-Italic.ttf", None]],
                        body=[["FiraSans-SemiBold.ttf", None]], accent=["#B8B5FF", "#9DB4FF"], mark=["dot", "diamond"]),
    "sacred_wisdom": dict(title=[["ArchivoBlack-Regular.ttf", None]], serif=[["Merriweather-BlackItalic.ttf", None], ["InstrumentSerif-Italic.ttf", None]],
                          body=[["Inter.ttf", "SemiBold"]], accent=["#D4A373", "#E9C46A"], mark=["square", "dash"]),
    "lh_hindi_1": dict(title=[["Khand-Bold.ttf", None]], serif=[["YatraOne-Regular.ttf", None]],
                       body=[["Mukta-ExtraBold.ttf", None]], accent=["#FFB347", "#FFD166"], mark=["square", "dot"]),
    "lh_hindi_2": dict(title=[["Teko.ttf", "Bold"]], serif=[["RozhaOne-Regular.ttf", None]],
                       body=[["Hind-Bold.ttf", None]], accent=["#9EF0B0", "#FFD6A5"], mark=["diamond", "ring"]),
}
TYPEWRITER = {"hays_mind", "sacred_wisdom", "safe_nights"}   # also the typewriter caption on a torn black bar


def card_sets(cid, seed):
    import random
    c = CARD_EN[cid]
    r = random.Random(seed)
    import gfx  # noqa: F401  (loads cards -> lhcards in the right order)
    import lhcards
    allow = {kind: r.sample(v, 3) for kind, v in sorted(lhcards.VARIANTS.items())}   # each channel: 3 of the 4 designs
    out = []
    for k in range(16):
        out.append({"name": f"K{k + 1:02d}", "bullets": r.choice(allow["bullets"]), "stat": r.choice(allow["stat"]),
                    "quote": r.choice(allow["quote"]),
                    "lh": {"title_font": r.choice(c["title"]), "title_upper": cid not in ("lh_hindi_1", "lh_hindi_2") and r.random() < 0.8,
                           "title_track": r.choice([0, 2, 4]), "body_font": r.choice(c["body"]), "serif_font": r.choice(c["serif"]),
                           "accent": r.choice(c["accent"]), "mark": r.choice(c["mark"]), "dim": round(r.uniform(0.42, 0.6), 2),
                           "dim_color": r.choice(["#0B0906", "#07090C", "#0A0A0A", "#120C08"]), "x": round(r.uniform(0.06, 0.1), 3),
                           "soft": "#ECE6DA", "bar": r.choice(["#E6DCCB", "#FFFFFF", c["accent"][0]]), "text": "#FFFFFF"}})
    return out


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
    fx_a, fx_mix, vig = AMB[cid]
    slot = SLOT[cid]
    fams = NIGHT_FAMS if cid == "safe_nights" else BRIGHT_FAMS
    v["grades"] = [{"name": "lk:" + lid, "lut_id": lid, "strong": True, "contrast": 1.0, "brightness": 0.0, "saturation": 1.0,
                    "gamma": 1.0, "sepia": 0, "extra": ""} for lid in A.look_ids(slot, fams)]
    styles_ = A.fxlib.FIT_DARK if cid == "safe_nights" else None
    v["overlays"] = [{"name": "amb:" + e} for e in A.effect_ids(slot, styles_)]
    s["overlay_alpha"], s["overlay_pair"] = fx_a, fx_mix > 1
    s["tint_layer"] = {"colors": TINTS[cid], "min": 8, "max": 18, "gradient": 0.5}
    s["grade"]["extra"] = ""
    s["channel"]["slot"] = slot
    v["card_sets"] = card_sets(cid, seed)
    s["rotate_pools"] = ["caption_sets", "grades", "overlays", "card_sets"]
    s["card_gap_s"] = 60 if cid not in ("ipa_300", "safe_nights") else 150   # sleep channels: fewer cards
    s["layout_hint"] = ("Mostly full. Text cards only where the words call for them: `bullets` when a line lists 2-4 things "
                        "(title + the points, `card.at` the spoken words of each point), `stat` for a count that opens a "
                        "section ('5 ideas' + a short subtitle: value = the count words, label = the subtitle), `quote` for the "
                        "hook line or the one sentence that matters most in a part (text = that line word for word, who empty). "
                        "At most one card a minute, never two in a row, nothing in the first 8 s except a `quote` hook.")
    v["texture"] = [{"name": n, "grain": g, "vignette": round(vig * k, 2)}
                    for n, g, k in (("clean", 0, 0.6), ("light", 2, 0.8), ("soft_edge", 1, 1.0))]
    v["overlay_strength"] = [0.85, 1.0]
    v["caption_sets"] = L.caption_sets(c["fonts"], c["colours"], c["positions"], seed=seed, tag=cid.upper()[:3], lang=c["lang"])
    if cid in TYPEWRITER:
        v["caption_sets"] += L.typewriter_sets(seed, tag=cid.upper()[:3] + "T", n=max(3, len(v["caption_sets"]) // 3))
    v["grade_jitter"] = {"rgb": 0.035, "saturation": 0.08, "brightness": 0.02}
    return s


def main():
    base = json.loads((STYLES / "lh_ambient.json").read_text())
    for k, (cid, c) in enumerate(CHANNELS.items(), 1):
        s = build(cid, c, base, seed=100 + k)
        (STYLES / f"{cid}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))
        v = s["variety"]
        print(f"{cid:14s} slot={SLOT[cid]} caption_sets={len(v['caption_sets'])} colour_looks={len(v['grades'])} "
              f"effects={len(v['overlays'])} card_sets={len(v['card_sets'])} fx_peak={s['overlay_alpha']} pair={s['overlay_pair']}")


if __name__ == "__main__":
    main()
