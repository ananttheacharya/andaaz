# Handoff: mom's side Android app (branch `claude/mom-android-ui`)

Written 2026-12-17 from a cloud Claude Code session that could not compile Android. Hackathon deadline: Dec 20, midnight IST.

## Start here

1. Open `android/` in Android Studio, let Gradle sync (installs SDK 35), or run `./gradlew :app:assembleDebug` from `android/`.
2. **The app has never been compiled.** Fix compile errors first. Library versions in `gradle/libs.versions.toml` were picked from memory (AGP 8.11.1, Kotlin 2.2.0, Compose BOM 2025.07.00, CameraX 1.4.2, Media3 1.8.0, Coil 2.7.0); bump or adjust if they don't resolve.
3. Run on a **real phone** (camera, mic, gravity sensor, speech). Try the full flow: Home → tips → record 30 s (a demo question is spoken at 25 s) → Done → dish name → servings → photo → Saved. Then open "Masala chai" → 2 follow-up questions → recipe card → Read aloud.

## Build status (2026-12-17, Windows)

- `:app:assembleDebug` builds. Versions moved to AGP 9.5.3 (built-in Kotlin, so no `kotlin-android` plugin and `kotlin { compilerOptions }` instead of `kotlinOptions`), Kotlin 2.4.21, Gradle 9.9.4, so Gradle runs on Android Studio's bundled JBR (Java 25). Library versions unchanged.
- On Windows, if Gradle fails with "Unable to establish loopback connection", give Java a short temp dir: `set JAVA_TOOL_OPTIONS=-Djdk.net.unixdomain.tmpdir=D:\tmp` (any short existing path).
- `local.properties` (not committed) needs `sdk.dir` pointing at the SDK.

## Running against the API (2026-12-18)

The app now uses `HttpRepository` (REST) instead of the fake repository. Start the API on the PC first:

```
uv run uvicorn tools.api:app --host 127.0.0.1 --port 8000
```

- `tools/api.py` wraps `run_capture_pipeline` and `apply_answers`. Default is mock mode (any clip becomes the mock masala chai, no AWS); `ANDAAZ_API_MOCK=0` uses Bedrock and the other live witnesses. State is kept in `.andaaz_cache/api/`.
- The emulator reaches it at `http://10.0.2.2:8000` (the debug default). For a phone on the same Wi-Fi, start uvicorn with `--host 0.0.0.0` and build with `-Pandaaz.api=http://<pc-lan-ip>:8000`.
- A finished capture is saved in the app's `files/pending/` and uploaded when the server is reachable; Home shows it as processing meanwhile.
- Ways in (Home): **Record a recipe**, **Choose a video** (system photo picker), **Paste a link** (clipboard, no typing), and **Share → Andaaz** from YouTube/Instagram/Chrome/gallery. Links go to `POST /captures {source_url}`: video hosts (YouTube, Instagram, Facebook, Vimeo, `.mp4`) run the video pipeline via yt-dlp; any other link is read as a recipe web page (schema.org Recipe JSON-LD, else page text) and built from text. The server refuses non-public addresses.
- Not built yet: deploy on AWS (API Gateway/Lambda, S3, DynamoDB), Cognito login, "something is wrong", answer audio upload, question frames/clips.

## What the app is

Mom's side only, per `docs/mom-ux.md` (in PR #1, branch `claude/mom-ux-spec`, not merged into this branch). Principle: mom only records and talks. No settings, no ml/grams, no progress or cost, big targets, every prompt spoken in her language. English + Hindi strings; follows the phone's language.

| File (`app/src/main/java/app/andaaz/`) | Role |
|---|---|
| `MainActivity.kt` | Nav graph: `home` → `heads_up` → `record` → `finish`; `questions/{id}` → `recipe/{id}`. Holds the in-progress `CaptureDraft`. |
| `ui/screens/HomeScreen.kt` | Recipe list + big red Record button |
| `ui/screens/HeadsUpScreen.kt` | 3 spoken tips; level line is **a guide only, never blocks Start**; skippable after 3 recordings (`data/Prefs.kt`) |
| `ui/screens/RecordScreen.kt` | CameraX preview + recording, Pause/Resume, Done (with confirm). Live question bubble (spoken), logs prompt start/end in recording time (`PromptWindow`). "Phone moved" voice nudge at most once a minute. |
| `ui/screens/FinishScreen.kt` | Dish name (voice), servings (voice or 4 buttons), final dish photo (Skip allowed), Saved |
| `ui/screens/FollowUpScreen.kt` | One question per screen: large frame, spoken question, hold-to-talk, optional choices; tap the frame plays the ±4 s clip (Media3) |
| `ui/screens/RecipeCardScreen.kt` | Final photo, ingredients in her words (`saidAs`), steps, Read aloud, "Something is wrong" (voice) |
| `ui/components/Components.kt` | `BigButton`, `QuietButton`, `FramePicture`, `HoldToTalk`, `ChoiceRow`, `PermissionGate` |
| `ui/theme/Theme.kt` | Beige/umber/amber palette, large type |
| `capture/CameraController.kt` | CameraX video (one file, pauses excluded from recording time) + photo |
| `capture/LevelSensor.kt` | Gravity-sensor roll + steadiness |
| `capture/LiveQuestions.kt` | `LiveQuestionSource`; `DemoLiveQuestions` emits one question at 25 s |
| `voice/Speaker.kt` | On-device TextToSpeech (stand-in for Polly) |
| `voice/VoiceInput.kt` | On-device SpeechRecognizer for hold-to-talk (stand-in for uploading answer audio) |
| `data/Models.kt`, `data/Repository.kt` | UI models mirroring the Recipe Graph; `FakeRepository` seeded with the chai recipe the pipeline produces for `eval/fixtures/chai_hinglish.json` |

## Stand-ins to replace (screens don't change)

- `FakeRepository` → REST client for `docs/api-contract.md`: `POST /captures` (presigned multipart upload of the video), `PATCH /captures/{id}` (dish_hint, servings), `POST /captures/{id}/final_photo`, `GET /recipes`, `GET /recipes/{id}/questions`, `POST /recipes/{id}/answers`. **No API exists yet** — the backend on `main` is a Python library (`run_capture_pipeline`), no Lambda/API Gateway/Cognito.
- `Speaker` → play Polly `audio_url` (or pre-recorded clips for languages Polly can't voice).
- `DemoLiveQuestions` → capture-mode WebSocket (`capture.start` / `capture.question` / `capture.answer` in PR #1's `schemas/live_protocol.schema.json`). P1.
- `VoiceInput` → record the answer audio and upload it (`audio_s3`); keep on-device text only for display.

## Known gaps / decisions

- Pause/resume stays in **one video file**; the spec's "each pause is a new part" is not done. Revisit when the upload is built.
- No login yet (spec: invite link or phone OTP via Cognito, set up by the learner).
- No notification for "2 quick questions" — Home shows it on the recipe row instead.
- Live question: mom's answer is captured in the video's own audio (no SpeechRecognizer during recording — it would fight CameraX for the mic). `ignored` is always false for now.
- Launcher icon is a placeholder vector.
- Question cap: friend's code on `main` caps open questions at 5; spec says 3. Not reconciled.

## Repo context

- `main`: friend's Python backend (`services/`), 689 tests pass offline; Astra off, Nova 2 Pro/Lite as reasoning; nothing run against real AWS yet. See `docs/HANDOFF.md`.
- PR #1 (`claude/mom-ux-spec`): mom UX spec + schema/API changes. Merges cleanly into `main`.
- Learner side (classic + live mode) UI: not started.
