# Arjun Ambient Video Maker: kasari chalaune (Guide)

Last update: 19 Oct 2026 (GPU render). App location: `Documents\Arjun Software\Arjun Ambient Video Maker`.
App kholne: **Arjun Software → Ambient → ⏻ Turn ON**.

---

## 1. Ek patak matra: channel (template) set garne

Channel bhaneko ek ota template ho, jasma sabai setting save hunchha (jastai "300 wala").
Ek patak ramro sanga milaunus, tyaspachhi hareek video yahi bata banchha.

Menu bata channel page kholnus. Tyaha yo kura milaune:

| Kura | Ke garne | Note |
|---|---|---|
| **Footage folder** | Footage bhayeko folder rojnus | Footage kahile dohorindaina (talako section 4 hernus) |
| **Background music** | Music file/folder rojnus | Music lai voice ko length samma dohoryayera jodinchha; voice lai chhuindaina |
| **Logo** | Logo PNG, position, size, opacity | Motion **none** rakhnus. Logo aafai hiddaina |
| **Colour** | Random look ON, tone **Bright** | Hareek video ma pharak colour aauchha |
| **Effects** | Effects ON | Hareek video ma 2 ota soft effect, aghillo video ko jasto dohorindaina |
| **Natural touch** | ON | Hand-held, breathing light, lens glow, grain |
| **Output folder** | Video kaha jane | |
| **When done → send to** | Captions wa Automation flow | Video sakepachhi aafai aghi janchha |

### ⚠️ SAVE (sabai bhanda important)
- App ma **auto save chhaina**. Manual save matra chha.
- Setting milayepachhi **💾 Save** thichnus. Mathi pill ma "✓ Saved" dekhinchha.
- "● Not saved" dekhiyo bhane save bhaeko chhaina. Tyaslai click garnus wa 💾 Save thichnus.
- Save nagari arko channel kholna khojnu bhayo bhane app le sodhchha.
- Queue ko video le **save gareko channel file** use garchha. Save nagareko change video ma lagdaina.

---

## 2. Naya video banaune (hareek din)

Menu → **New video (audio only)**

1. Channel rojnus. Footage ra music aafai load hunchha.
2. Voice audio file haru (wa folder) thapnus.
3. **"Start the N waiting video(s)"** button thichnus.
4. Basnus. Kunai kura garnu pardaina.

Yo page naya video ko lagi matra ho.

### Banisakeko (purano) video ma kehi thapne: 4 ota page
Menu → **Old videos → new look** ra yesko muni 3 ota sub-page. Voice, length ra kram sabaima jasta ko testai rahanchha. Naya footage lagdaina.

| Page | Ke garchha |
|---|---|
| **Old videos → new look** | Sabai naya: colour + effect + logo + frame |
| 🎨 **Colour + effects only** | Colour ra effect matra. Ujyalo, rangin, hareek video ma pharak colour. Logo/music hudaina |
| 🎵 **Background music only** | Picture jasta ko testai copy hunchha (render hudaina, chhito). Music video jati lamo chha teti samma dohoryayera jodinchha ra video ko awaj muni halinchha. Voice lai kehi gardaina |
| 🏷 **Logo only** | Logo matra halne, aru kei badlidaina |

Tarika: 1. channel rojnus (output kaha jane) → 2. video wa folder thapnus → 3. music/logo rojnus → **Add & start**.

### Banisakeka video herna
Menu → **Made videos**

---

## 3. Video banda k k hunchha (stage)

| Stage | Matlab |
|---|---|
| **music** | Background music voice ko length samma jodindai chha |
| **render** | Footage + colour + effect + logo banaudai (6 part, sangai) |
| **finish** (join) | Sabai part jodindai, sound thapindai |
| **qc** | Aafai check: length, picture freeze, kalo screen, colour gayo ki, sound |

Last ma 99% ma kehi ber basna sakchha. Tyo atkeko hoina, join/check bhaidai chha.

**QC fail bhayo bhane** video aghi pathaudaina. App le ek patak aafai feri banaune koshish garchha.

---

## 4. Footage ko rule

- Footage kahile dohorindaina. Ek video ma jaha samma use bhayo, arko video tyaha dekhi suru hunchha.
- Example: aaja 2 ghanta ko video banayo bhane, 10 din pachhi kholda pani tyahi thau bata (jastai 2:00 bata) suru hunchha.
- Pura use bhaeko file `_used` folder ma janchha. Thulo file ko bachyo bhag `[rest].mp4` bandai.
- Kahile pani permanently delete hudaina. "Send to Recycle Bin" button manual ho.
- Video fail bhayo bhane footage position aghi badhdaina (tyo footage feri use hunchha).
- Footage sakna lagyo bhane app le bhanchha: **naya footage thapnus**.

---

## 5. Queue ka buttons

| Button | Kaile use garne |
|---|---|
| **⟲ Again** | Banisakeko video feri banaune (picture bigryo wa naya look chahiyo). Purano file "(old)" bhanera rakhinchha |
| **🎨 Colour of this video…** | Wait gardai gareko video ko colour source / tone badalne |
| **Stop** | Rokne. Banisakeka part haru rakhinchha; Start garda tyahi bata chalchha (setting badleko bhaye tyo part feri banchha) |

---

## 6. Captions (Caption Maker)

- "When done → Captions" rakheko chha bhane video sakepachhi aafai Caption Maker ma janchha.
- Caption Maker 2.8.5 ma bistarai boleko awaj (music muni) pani samatchha. Last ma caption nahune problem fix bhaeko chha.
- Caption Maker update bhayepachhi **ek patak OFF → ON** garnus.
- Video ⟲ Again garnu bhayo bhane tyasko caption pani naya video ma feri garaunus.

---

## 7. CPU / GPU (render speed)

- **GPU render (19 Oct)**: hand-held camera, breathing light, lens glow, grain, colour look, Filmora recipe (cube + overlay clips), black layer, darker edges, effects, logo (hop logo pani), frame sabai graphics card (RTX 4080, OpenCL) ma banchha. Look CPU jasto nai ho (side-by-side test garera milayeko).
- Queue ko video ko recipe ma **render: GPU** dekhinchha. GPU le garna nasakne kura (text logo, frame ma picture sano garne "shrink", Filmora ko auto white balance, old film, tint) bhayeko video aafai **CPU** ma banchha. Kei bigrinna.
- GPU ma kei error aayo bhane app le tyo video aafai CPU ma feri banauchha.
- GPU bela footage CPU le decode garchha (graphics card look ra encoder lai chhodchha). 6 part sangai = sabai bhanda chhito (napeko).
- Speed (tero PC ma napeko, 1080p, 2 effect bhayeko look, 6 part sangai): purano 2.35x realtime → CPU halka 3.6x → **GPU 9.2x**. Matlab ~4x chhito.
- **Caption Maker ra Ambient sangai chalaunda** dubai dhilo hunchha. Sakincha bhane ek pachhi arko chalaunus.
- Ambient OFF garda sabai ffmpeg pani band hunchha.

## 8. Problem aayo bhane

| Problem | Ke garne |
|---|---|
| Setting change garyo tara video ma lagena | 💾 Save thichyo? Pill ma "✓ Saved" chha? |
| Video ko colour sab same / grey | 19 Oct ma fix bhayo (lens glow bug). Aba QC le grey video rokchha |
| Logo galat thau ma / hiddai chha | Channel → Logo → motion **none**, position milaunus → 💾 Save |
| Picture freeze bhayo | 19 Oct ma fix bhayo. QC le join ma check garchha. ⟲ Again garnus |
| Last ma caption chhaina | Caption Maker 2.8.5 chha ki check garnus, caption feri chalaunus |
| Update pachhi pani purano jastai | App **OFF → ON** garnus (naya code tyaspachhi matra lagchha) |
| App kholdaina / atkyo | Arjun Software → Ambient → OFF → ON |

---

## 9. Yaad rakhne 5 kura

1. Channel ek patak milaune → **💾 Save**.
2. New video → channel → audio → **Start**.
3. Update aayo bhane app **OFF → ON**.
4. Caption ra Ambient sangai nachalaune (sakincha bhane).
5. Kei bigryo bhane **⟲ Again**. Purano file rakhinchha, kei delete hudaina.

---

## Aaune features (aile chhaina)
- Automation bata sidhai "Ambient video" box (channel + audio + footage → Captions → AI Check → YouTube).
- Start garda "Automation ma pathaune?" bhanera sodhne.
- Hareek voice file ko script dine (Script Sync).
- Caption style ra logo template random.
- Background mode (max 50% CPU/GPU).
