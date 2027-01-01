# Style `quiz`: how Muse makes these videos

A separate engine (`scripts/quiz.py` + `scripts/quiz_fx.py`). It changes no other file: a row whose Style is `quiz`
follows this page instead of SKILL.md steps 2, 4, 5, 6, 7 and 8. Steps 1 (inputs), 3 (voice), 9 (upload) and 10 (done)
stay as SKILL.md says.

Light effects (random per video, never over text or cards): soft moving background (particles, bokeh, twinkling
stars, rising dots), a slow zoom on the picture, a short sparkle / confetti / ring on the right answer, a pulse on the
countdown number, a soft vignette. With them a video renders about 2.2-2.7x faster than real time on 2 CPUs (3.6x
without).

What a video looks like: intro card with the title → (round card) → for every question: the voice reads the question
and its answers while they pop in → a countdown (ticks, last 3 louder) → the right answer lights up with a sound and
the voice says it plus one short true fact ("DID YOU KNOW?") → ... → a score card ("0-16 Keep going ... 37-40 Quiz
master") and the outro. Music is made new for every video. 2-minute tests up to 30-minute videos (about 90-110
questions).

Why it is safe for monetization at scale (YouTube's inauthentic-content policy, July 2025 / July 2026): every video
draws its own look and sound, and the recipe is redrawn when it is too close to any of the last 40 quiz videos
(`$WORK/quiz_looks.json`); the spoken lines are said in several ways chosen per question; every question gets a real
fact (educational value); every picture is new; `$WORK/quiz_ledger.json` refuses any question already used in an
earlier video. **Your part of that is the content**: real, checked facts, fresh questions, a new intro and outro for
every video.

## Every video different, at 10,000 or 100,000 videos

Before 17 Dec 2026 a new video was compared only with the last 40 quiz videos and `quiz_looks.json` was cut at 400, so
video 500 could look like video 3. Now:
- **Every earlier look counts.** `quiz_looks.json` keeps every video's look (`{"t", "v": "palette|bg|...|bg_shift"}`,
  about 180 bytes a video, 18 MB at 100,000) and is never trimmed. With `Settings.shared_history_folder` the looks of
  every other Muse of the channel are merged in too (`history.py`).
- **The rules** (`scripts/quiz_fx.py`): against any earlier video at most 6 of the 10 screen choices (palette,
  background, layout, card, type, timer, header, reveal, transition, frame) and at most 12 of all 21 choices the same;
  against the last 40 videos at most 4 screen choices and 8 of all. On top of that every palette is turned by a random
  hue (-14..14 degrees) per video, and with `bg_shift` every question has its own background colour.
- **How:** `quiz.py` scores a draw by how far it goes over those rules against every earlier video, then improves it
  one choice at a time (coordinate descent over every value of every choice the row's Notes don't force), up to 40
  fresh starts, until nothing is broken. `quiz_recipe.json` → `look_check` says how close the nearest earlier video is
  (`ever_screen`, `ever_all`, `recent_screen`, `recent_all`), how many videos it was compared with and `rules_broken`
  (0 unless the Notes force many choices; then it is logged).
- **Measured** (17 Dec 2026, 2 CPUs): 2,000 and 3,000 videos made one after another: every one kept every rule
  (5-50 ms a look). A new video against 100,000 random earlier looks: every rule kept, under 1 s; against 200,000:
  every rule kept, 1.4-5.6 s.

## Options (in the row's `Notes`, no new columns)

    quiz: think=7; pictures=every; lang=en; layout=random; palette=random; timer=random; music=random

| option | values (default first) |
|---|---|
| `think` | seconds to answer: random 5-8, or a number 3-20 |
| `pictures` | `every` (one AI picture per question) · `half` (every other question) · `off` |
| `lang` | `en` · `es` · `hi` · `ru` (blank: Settings `language`, else `en`) |
| `palette` `bg` `layout` `card` `label` `fonts` `timer` `reveal` `header` `transition` `intro` `frame` `tick` `chime` `music` `pic_look` | `random` (default) or one of the names listed in `scripts/quiz_fx.py` (100 colour sets, e.g. `teal_night`, `rose_pastel`, `midnight`). Every option you force makes it harder to keep the look rules above |
| `hue` | a number -30..30: how far the palette is turned (default random -14..14) |
| `ambient` | light moving background: `particles` · `bokeh` · `twinkle` · `rise` · `snow` (small faint flakes falling, only behind the cards) · `none` (random) |
| `zoom` | slow picture zoom: `slow_in` · `in_left` · `in_right` · `off` (random) |
| `sparkle` | on the right answer: `sparkle` · `confetti` · `ring` · `none` (random) |
| `vignette` | `soft` (corners 18 % darker) · `off` (random) |
| `bg_shift` | `per_question` (each question gets a new background colour, same layout; only colours where the header text still reads) · `off` (random) |
| `pace` | `classic` (voice reads the question, all 4 answers and a fact every time: ~26 s a question) · `fast` (sets `speak=question`, `facts=some`, `think` 4-5, a shorter hold after the answer: ~13 s a question) |
| `speak` | `all` · `question` (the voice says only a short number and the question; the answers pop in on screen as it ends) |
| `facts` | `every` · `some` (about 1 question in 5, never the first, always the last) · `off` |

### pace=fast (2 Jan 2027, Brain Check Game)

Why: the channel's videos spent ~26.6 s on each question (V0033: 50 flags in 22:12) while the quiz channels that
get 100K-6M views spend 9-18 s (Flag Atlas 10-18, Quiz Wisely 12.5, Super Quiz 9, Quiz Magnet ~12). They show the
picture, say little, and let the timer run. Measured on the 50-question sample with `pace=fast`: read 4.9 s + think
4 s + reveal 4.5 s = 13.4 s a question (was 26.6), 50 questions = 11.7 min.

Writing quiz.json for `pace=fast`:
- `q`: a short clue, 4-8 words, no "What is it?" on the end (the screen shows the picture and the answers).
- `fact`: 14 words or fewer: only about 1 in 5 is said, so make each one a surprise, not a definition.
- `intro`: one promise plus the open loop (e.g. the last ten stump almost everyone / a bonus item at the end).
- Picture-first titles only (objects, maps, flags, shapes, faces of the past): a quiz the viewer can answer from the
  picture alone.

### What the most-watched quiz videos do, and the option that gives it

Studied 17 Dec 2026: Quiz Plug "Guess the Logo in 3 Seconds" (23.2M views), Quiz Blitz "Guess All 195 Flags" (13.9M)
and "50 Questions Everyone Should Know" (2.1M), Quiz Dino "Guess the Country by Emoji" (10.7M), Quiz Madness
"100 Questions Everyone Should Know" (9.0M), Fun Quiz Questions "100 Questions" (5.5M). These are looks seen across
them, not copies of any one channel: every video still draws its own mix.

| what the top videos do | option value |
|---|---|
| answer cards like cut-out stickers: a white edge and a drop shadow | `card=round_sticker` / `pill_sticker` / `soft_sticker` / `sharp_sticker` |
| the picture as a white-bordered sticker photo | `frame=sticker` |
| a timer bar that goes green, yellow, red with a knob on its edge | `timer=traffic` |
| wrong answers crossed out with a red X, the right one pops | `reveal=cross` |
| a big question-number badge top left | `header=badge` |
| a wallpaper of faint ? ! * marks | `bg=icons` |
| round, friendly, heavy type | `fonts=fredoka` · `lilita` · `baloo` (baloo also does Hindi) |
| a bold paint curtain between questions | `transition=drip` |
| the next question opening as a ringed circle from the centre | `transition=iris` |
| a new background colour every question | `bg_shift=per_question` |

Leave everything on random unless the user asked for a look: that is what keeps videos apart.

## Steps

`Q = python3 $SKILL_DIR/scripts/quiz.py`, `J = $WORK/jobs/<ID>`.

1. **recipe**: `Q recipe --job J --title "<the row's Title>" --notes "<the row's Notes>" --language <Settings.language> --minutes <row Minutes>`.
   It answers `questions_to_write`. **The title's numbers win over Minutes**: "40 Questions" = exactly 40 questions
   (`exact: true`), "8 Seconds Each" = 8 s to answer, "10-Minute" = that length. If it answers `title_conflict`, mark
   the row `FAILED` with that text (the user fixes the title). Bad option → `FAILED` with its error.
2. **research + quiz.json** (replaces SKILL.md step 2). Read the row's Title and Notes. Research the topic on the web:
   every question and every fact must be checked against a reliable source (encyclopedia, government, museum,
   university, major newspaper); put the sources in `J/sources.md`. Then write `J/quiz.json`:

   ```json
   {"language": "en",
    "title": "<the row's Title, exactly>",
    "intro": "<1-3 spoken sentences written for THIS video: what it tests, how many questions, keep score>",
    "outro": "<1-3 spoken sentences, new for this video: count your points, say your score in the comments>",
    "rounds": [
      {"name": "Easy", "questions": [
        {"q": "Which planet is known as the Red Planet?", "options": ["Venus", "Mars", "Jupiter", "Mercury"],
         "answer": "Mars", "fact": "Mars looks red because its dust is full of iron oxide, the same thing as rust.",
         "picture": "a rusty red planet glowing in a starry sky"},
        {"kind": "tf", "q": "Honey sealed in a jar can stay edible for thousands of years.", "answer": true,
         "fact": "Pots of honey found in ancient Egyptian tombs were still good to eat.",
         "picture": "a glass jar of golden honey with a wooden dipper"}
      ]},
      {"name": "Medium", "questions": []},
      {"name": "Hard", "questions": []}
    ]}
   ```
   Rules:
   - **Keep every promise of the title.** Exactly the number of questions it names (`check-quiz` refuses any other
     number); and the kind of question it names, for every question: "True or False" → all `tf`; "Which Came First" →
     all 2-answer "which came first" pairs; "Odd One Out" → every question "Which is the odd one out?" with 4 answers;
     "Which State Am I? 50 Clues" → one clue per state, all 50 states once; "From Its Famous Landmark" → the picture
     shows that landmark (no name or text on it); "Guess the Country From 3 Facts" → three facts in each question;
     "Who Said It" → a quote and 4 speakers; "Is It in the Bible or Not" → tf, answer true only for real verses;
     "Spell It Right" → 4 spellings, one right; "Rare English Words" / "Forgotten Words" → the word and 4 meanings;
     "Mental Math" → a sum with 4 numbers. Seniors titles ("Over 60", "1950s or 60s", "Grandparents") → questions
     those viewers grew up with, never insulting or about health.
   - Without a number in the title: `questions_to_write` questions (±10 %). Over 15 questions: 3-5 rounds getting harder (Easy, Medium, Hard,
     Expert...), each round at least 4 questions. Under 15: one round (`"questions": [...]` without `rounds` is fine).
   - Mix the kinds: mostly 4 answers; about 1 in 6 true/false (`"kind": "tf"`); a few 2-answer ones ("Which came
     first?", "Which is bigger?"). 3 answers is allowed too. Wrong answers must be believable, never silly.
   - `answer` = the right answer's exact text (true / false for tf). The engine shuffles the answers itself (numbers
     are put in order), so write them in any order. `"keep_order": true` keeps your order (e.g. "Older or newer?").
   - Questions 8-220 characters, answers at most 60, one clear right answer only, nothing that changes over time
     (no "current", "latest", prices, records that move, ages of living people) unless the title is about that year.
   - `fact`: one true, surprising sentence (15-260 characters) that teaches something beyond the answer.
   - `picture`: what the picture shows, 4+ words, one clear subject, no text in it. It may show the topic but must not
     give the answer away when the question asks to name what is shown. Never a real or famous person, a logo, a
     brand, a film or TV still, a cartoon character, an album cover or a flag with text.
   - Safe topics only: no questions about real living people's private lives, no medical / money advice, no
     politics or religion opinions (Bible trivia about what the text says is fine), no tragedies as trivia, no
     copyrighted songs, films, games or characters to guess.
   - Write in the video's language (`language`). Hindi in Devanagari.
   - `intro` and `outro`: never the same as an earlier video's. No "Hello", "Welcome back".
   Also write `J/description_intro.txt`: 2-3 sentences about what this quiz covers (no disclaimer, no hashtags).
3. **check**: `Q check-quiz --job J`. Fix what it lists and run it again (max 3). If it says questions were already used
   in an earlier video, replace those questions with new ones (new subject, not reworded).
4. **script**: `Q script --job J` writes `script.txt` (every spoken line). Do not edit script.txt.
5. **voice** = SKILL.md step 3: `ai33.py preflight` + `ai33.py tts --job J --voice <id> --speed <s>` on that script
   (the whole of it in one go; it writes `transcript.srt` too).
6. **plan**: `Q plan --job J`. It cuts the voice between lines (in the pauses) and times every answer to the word.
   `cuts_without_pause` above about 10 % of the lines means the voice ran lines together: make the voice again.
7. **pictures** (unless `pictures=off`): `Q prompts --job J` → make every picture in `J/needs_muse.json` with your image
   tool (prompt as it is, 16:9, at least 1280 px wide, one tool and model for the whole video), save at `save_as`,
   **look at each one** and redo bad ones as SKILL.md 5s says (text or letters in it, a real or famous face, a logo,
   broken hands or eyes, or a picture that shows the answer written out). Log redos in `state/picture_redos.json`.
   Then `Q check --job J` until ok.
8. **render**: `Q render --job J [--music auto|none|<file>] [--music-db -21] [--logo <channel logo png>]`.
   `auto` (default) = music made new for this video. A row's Music set to `drive_folder`: download one track to
   `J/music.mp3` and pass `--music music.mp3`; `none` = no music. It writes `out/video.mp4`, `description.txt`
   (your description_intro + `Timestamps:` for the rounds) and `timestamps.txt`, verifies the video, and records the
   questions and the look so later videos never repeat them. About 3-4x faster than real time on 2 CPUs.
9. **review**: look at 6 frames spread over the video (a question with its answers, a countdown, a reveal with its
   fact, the score card): text inside its cards, nothing cut off, pictures right. `Quality` = `quiz`. Put the
   `timestamps.txt` lines in the row's `Notes` under a line `timestamps:`.
10. **upload** = SKILL.md step 9, with this `description.txt` as it is.

Re-check a finished video: `Q verify --job J`. A REDO deletes the job folder as usual; its questions stay in the ledger
under the same ID, so the remade video may use them again (the check skips its own ID).
