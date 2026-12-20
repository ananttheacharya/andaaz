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
| `kind: "portion"`, `target.ml`, `tolerance.rel`, `target.ingredient` | Fill line in the learner's bowl. Shown only for 25–95 % of the bowl's capacity: the weighed demo katori (260 ml, about 65–247 ml) or the bowl ARCore measured; smaller amounts are spoon-measured. If a step has both a portion and a doneness check, doneness wins. |
| `kind: "doneness"`, `target.color_ref_lab` (3 numbers, CIE Lab), `tolerance.delta_e` | "Looks like mom's colour" and "getting darker than mom's". |

If you rename, remove or change the meaning of any of these, write it in the contract log first and tell the other side.

### Contract log (newest first)
- 2026-12-20, recipe: new `GET /health` (open) and `GET /me`. When the server has `ANDAAZ_COGNITO_POOL_ID`/`ANDAAZ_COGNITO_CLIENT_ID` set (the EC2 deploy does), every route except `/health` and `/assets/...` needs `Authorization: Bearer <Cognito id or access token>`, else 401. Without them (local dev) nothing changes. Graph unchanged.
- 2026-12-19, recipe: new route `GET /recipes/{id}/voice?servings=` -> `{voice: "Kajal", lines: [{key, kind: "step"|"question", ref, text, language, audio_url}]}`. `ref` is the step or open-question id; `audio_url` is `/assets/{id}/voice/<hash>.mp3` or null (voice off or Polly failed: speak `text` on-device). No change to the graph or the existing routes.
- 2026-12-19, recipe: the team uses Parth's AWS project 926663363479, which is locked to **ap-southeast-2** (Sydney); us-east-1 is denied. The rule below still says us-east-1 until the pipeline runs there. Nova 2 Lite will be `global.amazon.nova-2-lite-v1:0`. No graph changes.
- 2026-12-19, recipe: mom's questions no longer contain ml or g (`spoken_amount`). A W7 colour measured with `white_balance_reference: "self"` stays evidence only and is never written to `color_ref_lab`. The region is us-east-1, not Sydney.
- 2026-12-18, learner: no graph changes. The live fill check uses the tighter of `tolerance.rel` and ±15% for a match. The recipe can still request a narrower band.
- 2026-12-18, learner: `color_ref_lab` must be measured with surround white balance (`andaaz_metrology.color.mean_lab(..., reference_mask=surround_reference_mask(...))`, PR #5). Recipes measured the old way give wrong doneness matches. **Recipe side: re-measure existing recipes.**

## Rules both sides keep
- **Mom-side UX** (`docs/mom-ux.md`, branch `claude/mom-ux-spec`): mom only records and talks. No ml, no settings on her side, and the level indicator is a guide only. The learner side may show ml and ask about the bowl, but mom's side never does.
- **Never push to `main`.** Work on a branch and merge through a PR.
- Never commit secrets (`~/.gradle/gradle.properties` holds the API keys) or `android/gradle/gradle-daemon-jvm.properties`.
- AWS: everything runs in **us-east-1** (profile `bharat-builds`); see `docs/aws-setup.md`. Pegasus 1.5 and Marengo 3.0 are served only through `us.`/`eu.` inference profiles, so Sydney can't run the pipeline.

## Build and test
- Python: `PYTHONUTF8=1 uv run pytest tools services -q -p no:warnings`
- API: `uv run uvicorn tools.api:app --host 127.0.0.1 --port 8000`, and for a phone over USB, `adb reverse tcp:8000 tcp:8000`
- Android, from `android/`: `./gradlew :app:testDebugUnitTest` (vision tests run on the JVM with desktop OpenCV) and `./gradlew :app:installDebug`
- The app has one launcher icon, **Andaaz** (package `app.andaaz`). First launch asks Record or Cook and remembers it (`Prefs.side`); each home has a link to switch.

## Branches and PRs
| Branch | PR | What | Side |
|---|---|---|---|
| `integration/ultra-merge` | #6 | Merged #1–#5 into `main` | both |
| `claude/back-arrow` | #7 | Back arrow on screens below a home (merged) | learner |
| `visual` | none | Plan v5 docs (Jev model routing) | recipe |

#1–#5 were merged through #6 and are closed. Start new work from `main`.

## Status

### Learner side (Parth)
_Updated 2026-12-19_
- **Done:** classic and live cooking, scaled step text, winter theme, OpenCV rim and colour checks, clipped fill arcs, no manual picker. Fill level is calibrated on a weighed pour (OnePlus 9R, 10 × 6.5 × 3.6 cm steel katori, blue water, 20–176 g): once still, it reads within ~10% from 41 to 176 ml on that setup. The over-pour warning waits for a steady level.
- **One app (checked on the emulator):** the separate "Andaaz Cook" launcher is gone. `MainActivity` → `AndaazApp` opens a welcome screen (Record a recipe / Cook a recipe) on first launch, remembers the pick in `Prefs.side`, and each home has a quiet "… instead" link to switch. A share always opens the recording side. `LearnerActivity` is now `learner/CookApp.kt` (a composable, same screens). Mom's side otherwise unchanged. Screens below a home have a back arrow (#7).
- **On `main`, UNTESTED on a phone:** ARCore bowl scan (`ArBowlScanView`, `BowlGeometry`). On a fill step, live mode first measures the empty bowl's rim, depth and wall shape in cm with ARCore depth (works on the OnePlus 9R), then CameraX resumes with that bowl's own ml curve. The weighed katori keeps its calibration; no depth or a failed scan keeps the assumed katori. Only checked with synthetic depth maps on the laptop.
- **Next:** try the scan on the phone, then weigh pours in 2–3 different bowls. Hindi spoken lines.
- **Known limits:** until the ARCore scan is verified, other bowls may be treated as the weighed katori's size and be off, sometimes a lot. Accuracy also depends on camera angle: an earlier pour at a lower angle read 45 g as 54–58 ml. While pouring, readings lead the scale, so "mom's amount" can show a few ml early. A steel rim against a white wall at a low angle may not be found: look down more steeply. Clear water still needs an empty, still bowl at the start.

### Recipe-making side (Anant)
_Updated 2026-12-19_
- **Done:** capture pipeline (witnesses W0–W8, ASR fusion, orchestrator, verifier, clarify), catalog, metrology, REST API for mom's side. Mom's questions have no ml. Doneness colour is surround-balanced only. A run with no speech or video witness now warns.
- **Now:** megamerge of #1–#5 into `main` (#6). 702 Python tests pass; the API ingest end to end on 4 CC clips passes with mock models. Transcription hackathon push: see `docs/transcription-handoff.md` for the plan (Transcribe + Polly Kajal + eval harness, deadline Dec 20 ~10 PM IST).
- **Also done (branch `claude/focused-dirac-k4r373`):** eval harness `uv run python -m andaaz_eval` (5 offline fixtures, witness ablations; with all witnesses 5/5 dishes, recall 1.00, amounts 0.96; recall drops to 0.39 without speech). Transcribe custom vocabularies from the catalog (`andaaz_capture.transcribe_vocab`, opt-in via `ANDAAZ_TRANSCRIBE_VOCABULARY`), untested against real Transcribe. **Polly Kajal voice, tested on real AWS:** `GET /recipes/{id}/voice` gives each step line and open question with an `audio_url` (opt-in `ANDAAZ_ENABLE_POLLY=1`; null means speak on-device).
- **Deploy (2026-12-20, branch `claude/focused-dirac-k4r373`):** `infra/andaaz-stack.yaml` (CloudFormation, ap-southeast-2) makes the Cognito user pool + Android app client, an EC2 t3.medium running the API (systemd, port 8000, Elastic IP), its role (S3 bucket, Polly, SageMaker invoke, Rekognition) and the Sarvam key in Secrets Manager. `infra/package.py` uploads the code to S3 and updates the server. Speech is **Sarvam saaras:v3** (W4 API backend: near-perfect Hindi, 1–3 s per chunk) plus optional W10 Whisper; capture files are copied to S3. Rehearsed from the packaged tarball with S3 + Sarvam + Polly: upload → recipe → Kajal voice works. MadhavClaude can launch EC2 but not CloudFormation/Cognito/IAM, so Parth deploys the stack. The Android app still needs a sign-in screen (Cognito `InitiateAuth` USER_PASSWORD_AUTH) and the Bearer header.
- **Next:** live run on AWS in **ap-southeast-2** (team decision: Parth's project only; the region and model IDs in code still say us-east-1 and are not changed yet). Spike first (Nova 2 Lite as `global.amazon.nova-2-lite-v1:0`, one Transcribe job, bucket `andaaz-media-926663363479-ap-southeast-2`), then the 4 clips. Return capture `warnings` from `GET /recipes/{id}`.
- **Known limits:** no real model has been called yet. Mock mode returns the same chai recipe for every video. **AWS, rechecked 2026-12-19 late, ap-southeast-2, `MadhavClaude` key:** IAM policy is in. S3 works and bucket `andaaz-media-926663363479-ap-southeast-2` now exists (put/get/delete ok). Polly works. Transcribe is denied by an SCP (`p-azo520hl`) and every Bedrock model returns `ValidationException: Operation not allowed`: both are the Free plan, and the team won't use the Paid plan. **Replacement:** W10 `w10_whisper`, open-source Whisper on a SageMaker serverless endpoint (SageMaker create calls pass the plan; deploy with `python -m andaaz_capture.whisper_endpoint deploy`), opt-in `ANDAAZ_ENABLE_WHISPER=1`; recipes build with the offline rule-based builder. **W10 ran on AWS** (role `AndaazSageMakerExecutionRole`, serverless 3072 MB, the account's quota): a 50 s Hinglish voice-over gave all 6 chai ingredients with the right amounts, no Bedrock. Whisper writes Hinglish as English. Endpoint deleted after the test; redeploy takes ~3 min. Rekognition DetectLabels/DetectText work; Translate and Comprehend are plan-blocked. `tools/aws_probe.py` shows what each service allows. **Voice eval on AWS** (`python -m andaaz_eval.voice_eval`, Polly reads the fixtures, Whisper hears them): ingredient recall 0.54 vs 0.95 from exact words, so speech recognition is the bottleneck; auto mode beats forced Hindi (0.30). **Demo without Bedrock:** `ANDAAZ_API_MOCK=0 ANDAAZ_API_NO_BEDROCK=1 ANDAAZ_ENABLE_WHISPER=1 ANDAAZ_ENABLE_POLLY=1`, checked end to end through the API (upload → recipe → Kajal voice lines). Deploy the endpoint before the demo, delete it after. Details: `docs/transcription-handoff.md`.

## Asks for the other side
- **To recipe side:** re-measure `color_ref_lab` with surround white balance (see contract log). New captures get it automatically; recipes saved before this still need re-measuring.
- **To learner side:** `Speaker.kt` can play Polly audio now: call `GET /recipes/{id}/voice` (same `servings` as the recipe), play `audio_url` for a step's `ref`, and fall back to on-device TextToSpeech when it is null. Mom's questions are there too (`kind: "question"`), for the recording side's screens.
