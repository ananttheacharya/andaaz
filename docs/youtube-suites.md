# Testing on real YouTube cooking videos

Three independent suites, one per side of the app, all on real footage downloaded from YouTube. Media stays in gitignored `eval/data/`; manifests, labels, scenarios and code are in git. Everything runs offline on a laptop: no AWS, no keys.

| Suite | What it tests | Input | Run |
|---|---|---|---|
| **Ingestion** | Mom's side: video → Recipe Graph | 19 videos in `eval/manifests/wild_videos.yaml` (10 with hand labels in `eval/labels/`) | `uv run python -m andaaz_eval.ingest_suite` |
| **Output** | What the learner's phone receives from the API | every graph the ingestion suite made + the 5 offline fixtures | `uv run python -m andaaz_eval.output_suite` |
| **Live mode** | The phone's camera checks and voice on real cooking footage | 7 clips in `eval/manifests/live_videos.yaml`, 8 scenarios in `eval/live/*.yaml`, voice corpus `eval/live/voice_commands.tsv` | see below |

## Setup

```bash
uv run python -m andaaz_eval.fetch            # downloads every manifest video into eval/data/youtube/<id>/ (~700 MB)
```

Each video gets its own folder (`source.mp4`, any captions, `fetch.json`). The download uses the pipeline's own yt-dlp call, so it is exactly what mom's "paste a link" gets. It needs Node or Deno on the PATH for YouTube's challenge.

## 1. Ingestion suite

`ingest_suite` runs every downloaded video through `run_capture_pipeline` the way a pasted link runs: mock=False, with the video's YouTube captions next to it. It is offline by default (captions W0 + W7 geometry + the rule builder); `--live` lets in whatever cloud witnesses the environment enables. It takes 3–8 minutes per video on a laptop (stabilising is the slow part), 3 at a time.

- Labelled videos are scored with `quick_score`: dish, ingredient recall and precision, amounts inside the label's range, add order (Kendall τ), step count.
- Every video gets robustness checks: it finished, the graph validates, it has a title, ingredients and steps, mom gets at most 3 questions and none mentions ml or g, no step shows a placeholder, and no ingredient is a filler word ("bell", "try", "subscribe").

Graphs land in `eval/data/runs/<id>/graph.json`; the report is `eval/data/runs/ingest_report.json`. `--rescore` scores saved graphs again without rerunning the pipeline.

## 2. Output suite

`output_suite` serves each graph through the real API (`tools/api.py`, TestClient, offline mode) and reads it the way `HttpRepository` does:

1. `GET /recipes` lists it ready; `GET /recipes/{id}` validates.
2. `?servings=` at half, double and 8: still valid, every amount moves the right way and never to zero, step text shows the new amounts.
3. `GET /recipes/{id}/voice`: one speakable line per step, no placeholders, `audio_url` null with Polly off.
4. Live-mode readiness with the phone's own rules (`VisionEngine.modeFor` / `fits`): which steps get a fill line (25–95 % of the 260 ml katori) or a doneness swatch, and whether `color_ref_lab`, `delta_e` and the portion's ingredient are usable.
5. `/live/voice` with the mock engine: start → ready, "agla step" → `step_update`, "set a timer" → `timer`, and the companion's system prompt carries every step and amount.

It runs with no media at all on the 5 fixtures (`--fixtures-only`).

## 3. Live-mode suite

The phone's live mode (`VisionEngine` + `LiveCook`, `parseCommand`) is plain Kotlin + OpenCV, so the JVM unit tests run the shipped code on real frames:

```bash
uv run python -m andaaz_eval.live_prep        # 4 fps, 480 px frames + mom's reference frame per scenario
cd android && ./gradlew :app:testDebugUnitTest --tests 'app.andaaz.eval.*' --rerun   # --rerun: the frames aren't Gradle inputs
cd .. && uv run python -m andaaz_eval.live_score -v
```

Each scenario (`eval/live/<id>.yaml`) names the learner's clip and time window, the frame whose pan colour is mom's "done" (from the same video or another one), the step and its check, timed voice lines, and what should happen: when "That looks like mom's colour" may first be said (or never), framing guidance, answers to spoken questions, step changes, and a chatter limit. The replay writes `events.tsv` (every spoken line, intervention, status and per-frame rim, quality issue, match and raw ΔE00 to mom's colour) and `debug/*.jpg` (the rim the phone used, every 2 s). Mom's reference is measured the phone's way (`RimFinder` + `PanColor`, surround white balance).

`LiveReplaySuite.voiceCommandCorpus` checks 55 things a learner says (English, Hinglish, Devanagari) against `parseCommand` / `asksAmount`. `must` lines fail the build; `gap` lines are what a learner would naturally say that the phone gets wrong today, printed but not failing.

Labelling rule: mom's reference frame must be at least 8 s before the end of the learner's clip when both come from the same video, because `DonenessTracker` smooths over about 5 one-second samples. `live_prep` warns when a scenario breaks it.

## Results, 2026-12-20

Laptop run, offline (no AWS on this machine), 19 + 7 videos downloaded with no YouTube blocks.

### Ingestion (captions + W7 + rule builder only)

All 19 videos finish without a crash and every graph validates. With captions alone, a recipe only appears when the video has real spoken captions:

| Video | Captions | Dish | Recall | Precision | Amounts in range | Order τ | Steps got/label |
|---|---|---|---|---|---|---|---|
| wild_masala_chai_01 | en (spoken) | yes | 1.00 | 1.00 | 0.86 | 1.00 | 11/6 |
| wild_gajar_halwa_01 | en | yes | 1.00 | 0.50 | – | – | 3/3 |
| wild_tilgul_01 | hi | no | 1.00 | 0.86 | – | – | 1/10 |
| wild_besan_chilla_01 | hi | no | 0.64 | 0.72 | 0.00 | – | 1/0 |
| poha, khichdi | only "[Music]" | – | 0 | – | – | – | empty |
| dal tadka, jeera rice, upma, rasam | none | – | 0 | – | – | – | empty |

Unlabelled: omelette (9 ingredients) and aglio olio (17) come out with ingredients but **titled "Untitled recipe"** (the dish isn't recognised from "omelet" or "spaghetti Alo Olio", and a pasted link doesn't keep the YouTube title); the Kannada, Tamil, Telugu, hostel-Maggi and scrambled-egg videos have empty or music-only auto-captions and come out empty. These need the speech witnesses (Sarvam, Transcribe) and the video witness (Nova), which the suite uses with `--live` on a machine with AWS access.

Fixed on this branch because of it:
- `17.9 g of sugar is unusual for Gajar ka halwa` reached mom (no g or ml on her side): such questions now ask "How much sugar did you use?" (`test_mom_questions_never_show_grams_or_ml_even_when_she_said_them`).
- `[Music]`-only captions gave mom a blank recipe with no warning: the pipeline now warns whenever the recipe comes out empty (`test_music_only_captions_warn_instead_of_a_silent_blank_recipe`).
- `quick_score` crashed on labels whose ingredients have no `catalog_ref`.

### Output (24 graphs: 19 real + 5 fixtures)

Every graph passes every check: served and listed ready, valid at ×0.5, ×2 and 8 servings with amounts moving the right way and step text rescaled, one speakable voice line per step, usable live-mode fields, and the mock companion moves the step on "agla step" and starts a timer. Live mode would show a doneness swatch on 8 real steps and a fill line on 2. Quality signal outside this suite: offline, most real recipes collapse into 1 step (aglio olio: 17 ingredients, 1 step).

### Live mode (8 scenarios, 1,896 frames, + 55-line voice corpus)

| Scenario | Result | What happened |
|---|---|---|
| chai_milk_selfref | FAIL | rim found on 100 % of frames, raw ΔE00 to mom's colour 1–4 for long stretches, but "mom's colour" never said (see below) |
| onion_kadai_selfref | FAIL | amount answer, pause/resume, Devanagari "अगला स्टेप" all right; "Keep the phone still" during spoon stirring; no "mom's colour" |
| upma_tadka_overhead | FAIL | ΔE falls 17 → 4.5 as the onions saute; no "mom's colour" |
| onion_golden_selfref | FAIL | rim locked on a small glint, not the kadai; a "pan" found on a raw-onion close-up with no pan |
| onion_saute_closeup | FAIL | "The camera looks blurry" on motion blur; "phir se bolo" repeats; no "mom's colour" |
| chai_cross_video | PASS | mom's close-up has no rim, so no colour reference; live mode only gives the time and high-heat nudges |
| upma_dry_roast_uninformative | PASS | colour barely moves; no false "mom's colour" |
| pov_kitchen_chaos | PASS | "Keep the phone still" three times, no false "mom's colour", 2 lines a minute |

**Why "mom's colour" never fires:** `DonenessTracker` needs smoothed ΔE00 ≤ `delta_e` (8) **and** `progress ≥ 0.85`, where progress = 1 − ΔE / ΔE(start → mom). On real pans the start-to-done change is only 12–19 ΔE, so the second gate means ΔE ≤ ~2–3, below the frame-to-frame noise of bubbles, steam and stirring. Handed to the learner side in `AGENTS.md`.

Voice corpus: all 44 `must` lines pass. 11 `gap` lines: "stop the timer" and "don't stop" **end the session**, "next to the stove" skips a step, "again the milk boiled over" repeats, and "done", "ho gaya", "हो गया", "hold on", "what did you say", "how did mom do it" and "what can I say" do nothing.

Not covered yet: the fill line on YouTube footage (no clip shows a katori being filled from the phone's angle; the weighed OnePlus replay in `ReplayTest` covers it), and real speech-to-text of the learner (the corpus is text as Android's recogniser would return it).
