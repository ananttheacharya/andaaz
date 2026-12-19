# AGENTS.md: read this before you start

Two people build Andaaz at the same time, each with their own AI coding agent. This file is how the two agents know what the other side is doing. It is the single source: `CLAUDE.md` only points here, so any agent (Claude, Codex, Gemini, Cursor) reads the same thing.

**Every agent working in this repo must:**
1. `git pull` and read this whole file before starting a task.
2. Update **your own side's** status block below when you start something, finish it, or change something the other side depends on.
3. Commit changes to this file on their own, with the message `AGENTS.md: <what changed>`, and push them with your work. Edit only your own side's block, plus an entry in the contract log, so the two sides don't get merge conflicts here.
4. Write anything the other side must act on under **Asks for the other side**, not just in chat.

## Who owns what

| Side | Person | Owns (edit freely) | Main dirs |
|---|---|---|---|
| **Learner side**: classic + live cooking, on-device camera checks (OpenCV) | Parth | everything the child sees and hears | `android/app/src/main/java/app/andaaz/learner/`, `.../live/`, `.../vision/`, `android/app/src/test/.../vision/` |
| **Recipe-making side**: mom records, pipeline builds the recipe graph | teammate (put your name here) | capture, witnesses, orchestrator, metrology, mom's screens | `services/`, `tools/api.py` (capture routes), `android/.../capture/`, `android/.../ui/screens/` (mom), `db/`, `eval/` |

Shared (change only with a note in the contract log): `schemas/`, `tools/api.py` recipe routes, `android/.../data/` (models and parsing), `docs/`.

## The contract between the two sides

The learner app reads one thing from the recipe side: the **Recipe Graph** (`schemas/recipe_graph.schema.json`), served by `GET /recipes` and `GET /recipes/{id}?servings=` in `tools/api.py` and parsed in `android/.../data/HttpRepository.kt`.

The camera checks in live mode depend on these fields of a step's `checks[]`:

| Field | Used for |
|---|---|
| `kind: "portion"`, `target.ml`, `tolerance.rel`, `target.ingredient` | Fill line in the learner's bowl. Shown only for 25–95 % of a 150 ml katori (about 38–140 ml); smaller amounts are spoon-measured. If a step has both a portion and a doneness check, doneness wins. |
| `kind: "doneness"`, `target.color_ref_lab` (3 numbers, CIE Lab), `tolerance.delta_e` | "Looks like mom's colour" and "getting darker than mom's". |

If you rename, remove or change the meaning of any of these, write it in the contract log first and tell the other side.

### Contract log (newest first)
- 2026-12-19, recipe: live voice protocol at `/live/voice` (see `tools/api.py`): phone sends `start`, 16 kHz PCM16 binary, `step`, `text`, `narrate`, `stop`; server sends `ready`, 24 kHz PCM16 binary, `transcript`, `interrupted`, `turn_end`, `step_update`, `timer`, `show_mom_clip`, `error` (`voice_unavailable` = use on-device speech). Learner display: kitchen rounding and counts for whole items (`HttpRepository.amount`).
- 2026-12-19, recipe: mom's questions no longer contain ml or g (`spoken_amount`). A W7 colour measured with `white_balance_reference: "self"` stays evidence only and is never written to `color_ref_lab`. The region is us-east-1, not Sydney.
- 2026-12-18, learner: no graph changes. The live fill check uses the tighter of `tolerance.rel` and ±15% for a match. The recipe can still request a narrower band.
- 2026-12-18, learner: `color_ref_lab` must be measured with surround white balance (`andaaz_metrology.color.mean_lab(..., reference_mask=surround_reference_mask(...))`, PR #5). Recipes measured the old way give wrong doneness matches. **Recipe side: re-measure existing recipes.**

## Rules both sides keep
- **Mom-side UX** (`docs/mom-ux.md`, branch `claude/mom-ux-spec`): mom only records and talks. No ml, no settings on her side, and the level indicator is a guide only. The learner side may show ml and ask about the bowl, but mom's side never does.
- **Never push to `main`.** Work on a branch and open a PR.
- Never commit secrets (`~/.gradle/gradle.properties` holds the API keys) or `android/gradle/gradle-daemon-jvm.properties`.
- AWS: everything runs in **us-east-1** (profile `bharat-builds`); see `docs/aws-setup.md`. Pegasus 1.5 and Marengo 3.0 are served only through `us.`/`eu.` inference profiles, so Sydney can't run the pipeline.

## Build and test
- Python: `PYTHONUTF8=1 uv run pytest tools services -q -p no:warnings`
- API: `uv run uvicorn tools.api:app --host 127.0.0.1 --port 8000`, and for a phone over USB, `adb reverse tcp:8000 tcp:8000`
- Android, from `android/`: `./gradlew :app:testDebugUnitTest` (vision tests run on the JVM with desktop OpenCV) and `./gradlew :app:installDebug`
- The app has two launcher icons: **Andaaz** (mom) and the **learner** icon. They are one package, `app.andaaz`.

## Branches and PRs
| Branch | PR | What | Side |
|---|---|---|---|
| `claude/mom-ux-spec` | #1 | Mom UX spec, schema and API changes | recipe |
| `claude/ui-themes-and-test-report` | #2 | Test report, UI theme mockups | both |
| `claude/studio-and-learner` | #3 | Android app: mom + learner, winter theme, scaled recipes | both |
| `claude/stoic-davinci-jivqza` | #4 | OpenCV checks in live mode (superseded by #5) | learner |
| `claude/brave-noether-ozky3w` | #5 | #4 + surround white balance, reliable fill level (auto bowl shape, ripples) | learner |
| `visual` | none | Plan v5 docs (Jev model routing) | recipe |

They stack: #1 ← #3 ← #4 ← #5. Merge them in that order.

## Status

### Learner side (Parth)
_Updated 2026-12-18_
- **Done:** classic and live cooking, scaled step text, winter theme, OpenCV rim and colour checks, clipped fill arcs, no manual picker. Fill level is calibrated on a weighed pour (OnePlus 9R, 10 × 6.5 × 3.6 cm steel katori, blue water, 20–176 g): once still, it reads within ~10% from 41 to 176 ml on that setup. The over-pour warning waits for a steady level.
- **One app (not yet checked on screen):** the separate "Andaaz Cook" launcher is gone. `MainActivity` → `AndaazApp` opens a welcome screen (Record a recipe / Cook a recipe) on first launch, remembers the pick in `Prefs.side`, and each home has a quiet "… instead" link to switch. A share always opens the recording side. `LearnerActivity` is now `learner/CookApp.kt` (a composable, same screens). Mom's side otherwise unchanged.
- **In branch, UNTESTED on a phone:** ARCore bowl scan (`ArBowlScanView`, `BowlGeometry`). On a fill step, live mode first measures the empty bowl's rim, depth and wall shape in cm with ARCore depth (works on the OnePlus 9R), then CameraX resumes with that bowl's own ml curve. The weighed katori keeps its calibration; no depth or a failed scan keeps the assumed katori. Only checked with synthetic depth maps on the laptop.
- **Next:** try the scan on the phone, then weigh pours in 2–3 different bowls. Hindi spoken lines.
- **Known limits:** until the ARCore scan is verified, other bowls may be treated as the weighed katori's size and be off, sometimes a lot. Accuracy also depends on camera angle: an earlier pour at a lower angle read 45 g as 54–58 ml. While pouring, readings lead the scale, so "mom's amount" can show a few ml early. A steel rim against a white wall at a low angle may not be found: look down more steeply. Clear water still needs an empty, still bowl at the start.

### Recipe-making side (Anant)
_Updated 2026-12-19, branch `recipe/live-aws-eval`_
- **Done:** verified eval labels (chai: spoken; jeera rice: on-screen text only) + `andaaz_eval.score`. Real-captions run on chai: dish, recall 1.0, precision 1.0, quantities 0.86, add order tau 1.0 (from 0.40 precision / 26 steps). API modes `ANDAAZ_API_MODE=mock|offline|live`; responses carry `warnings`/`error`. Mom gets at most 3 questions, none read-backs; her spoken answer to "tell us the recipe" rebuilds it. Paste-a-link: YouTube works again (yt-dlp JS runtime + merged streams), recipe pages without invented ingredients. Live voice companion `/live/voice` (Nova 2 Sonic default, Gemini Live switchable, mock) + Android `LiveVoice`. OpenCV 4.12: the app is 16 KB page-size compatible; your on-device replay tests pass on it.
- **Now:** waiting on AWS: the IAM user has no permissions yet (attach `docs/iam/andaaz-dev-now.json`, create an `andaaz-media-*` bucket in us-east-1). Gemini needs `GEMINI_API_KEY`.
- **Next:** live Bedrock run on chai + jeera rice (the no-speech case needs Pegasus/Nova to read on-screen text), then Nova Sonic voice on a phone.
- **Known limits:** steps from a written web page merge its alternative methods. Nova/Gemini voice untested against the real services.

## Asks for the other side
- **To recipe side:** re-measure `color_ref_lab` with surround white balance (see contract log). New captures get it automatically; recipes saved before this still need re-measuring.
- **To learner side:** _(none yet)_
