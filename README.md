<p align="center">
  <img src="docs/screens/readme/banner.png" alt="Andaaz: mom never measures. Her cooking video becomes a recipe you can scale, follow and cook live." width="100%">
</p>

<p align="center">
  <a href="https://github.com/ananttheacharya/andaaz/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/ananttheacharya/andaaz?label=release&color=D49A3A&style=for-the-badge"></a>
  <a href="https://github.com/ananttheacharya/andaaz/releases/download/v1.0.5/andaaz-v1.0.5.apk"><img alt="Download the APK" src="https://img.shields.io/badge/Download-APK-2A1A0F?style=for-the-badge&logo=android&logoColor=white"></a>
  <a href="https://github.com/ananttheacharya/andaaz/releases"><img alt="Downloads" src="https://img.shields.io/github/downloads/ananttheacharya/andaaz/total?color=A8641E&style=for-the-badge"></a>
</p>

<p align="center">
  <img alt="Android 8.0+" src="https://img.shields.io/badge/Android-8.0%2B-3DDC84?logo=android&logoColor=white">
  <img alt="Kotlin and Jetpack Compose" src="https://img.shields.io/badge/Kotlin-Jetpack%20Compose-7F52FF?logo=kotlin&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="AWS Sydney" src="https://img.shields.io/badge/AWS-ap--southeast--2-FF9900?logo=amazonwebservices&logoColor=white">
  <img alt="Amazon Nova 2 Lite on Bedrock" src="https://img.shields.io/badge/Bedrock-Nova%202%20Lite-232F3E">
  <img alt="Sarvam Saaras" src="https://img.shields.io/badge/Speech-Sarvam%20Saaras%20v3-E07A2E">
  <img alt="OpenCV on device" src="https://img.shields.io/badge/On%20device-CameraX%20%2B%20OpenCV-5C3EE8?logo=opencv&logoColor=white">
  <img alt="Bharat Builds Winter Hacks" src="https://img.shields.io/badge/Bharat%20Builds-Winter%20Hacks%202026-D49A3A">
</p>

<p align="center">
  <b><a href="https://github.com/ananttheacharya/andaaz/releases/download/v1.0.5/andaaz-v1.0.5.apk">Download the Android app (v1.0.5)</a></b>
  &nbsp;·&nbsp; <a href="https://github.com/ananttheacharya/andaaz/releases/tag/v1.0.5">Release notes and install steps</a>
  &nbsp;·&nbsp; <a href="infra/README.md#current-deployed-state-21-dec-2026">What is deployed</a>
  &nbsp;·&nbsp; <a href="#team">Team</a>
</p>

> *"Namak? Bas andaaz se."* Mom never measures. Andaaz learns her recipes anyway.

Andaaz turns a phone video of mom cooking and talking (Hindi, Hinglish, English and other Indian languages) into a structured recipe: ingredients with real amounts, steps with times and heat, and the colour the food should reach. Someone far from home then cooks it from their own phone, either from the written recipe or in **live mode**, where the camera and voice follow along step by step.

Built for **Bharat Builds: Winter Hacks** (WeMakeDevs × AWS, 17–20 Dec 2026).

<p align="center">
  <img src="docs/screens/readme/strip.png" alt="Welcome, family kitchen, a recipe, live cooking with the camera, and the profile" width="100%">
</p>

## Try it

1. On an Android phone (8.0 or newer, 64-bit) open **[andaaz-v1.0.5.apk](https://github.com/ananttheacharya/andaaz/releases/download/v1.0.5/andaaz-v1.0.5.apk)** (about 108 MB) and install it. Android asks once to allow installs from your browser; the [release notes](https://github.com/ananttheacharya/andaaz/releases/tag/v1.0.5) have the exact taps and the checksum.
2. Tap **New here? Create an account**, enter your name, email and a password (8+ characters with a number), then the 6-digit code from your email. Forgot it later? **Forgot password?** emails a code to set a new one.
3. Pick **I miss ghar ka khana**. Every account starts with two sample recipes, Black tea and German potato salad. Open one, change the servings, and tap **Cook live**.
4. Tap your picture at the top right for **your profile**: take a photo (front camera) or pick one from the gallery, and edit your full name and phone. You can also change your password or sign out there.

The app talks to the team's server on AWS in Sydney, so it needs the internet. The camera is required; the microphone is used for voice commands and recording.

## What it does

**Mom's side.** Mom props the phone up and cooks as she always does, talking as she goes, or pastes a YouTube, Instagram or recipe-website link. She never sees ml or grams. When the recording is processed she gets at most three short questions about anything unclear ("Was that a small teaspoon or a big tablespoon?"), and answers by voice.

**Sharing.** Recipes are private to the account that made them. **Share recipe** opens a sheet with WhatsApp, Copy link and More apps (and Stop sharing); whoever opens the link can create an account and cook the same recipe, but not change it.

<p align="center"><img src="docs/screens/readme/10-share-sheet.png" alt="The share sheet: WhatsApp, Copy link, More apps, Stop sharing" width="260"> <img src="docs/screens/readme/09-profile.png" alt="Your profile: photo, full name, phone, password, sign out" width="260"></p>

**The learner's side.**
- **The recipe:** the ingredient list with amounts in kitchen units, scaled to any number of people (spices scale more gently than flour), steps with times and heat, and Mom's own recording to **watch** or just **listen** to.
- **Live mode:** the phone is propped by the stove. Each step shows the ingredients it uses, to tick off by hand. The camera, using OpenCV on the phone, draws mom's fill line on your bowl, compares the pan's colour with mom's "done" colour, and asks you to fix the framing when it can't see. Voice commands work hands-free in English, Hinglish and Hindi ("agla step", "ruko", "kitna namak?").

## Architecture (as deployed)

Everything runs in AWS **ap-southeast-2 (Sydney)**. The CloudFormation template in [infra/](infra/README.md) creates the server, sign-in and roles, but a few parts were set up by hand (Bedrock model access, one IAM policy, the S3 bucket, the Sarvam key). [infra/README.md, "Current deployed state"](infra/README.md#current-deployed-state-21-dec-2026) lists what is live today, what the template creates and what must exist first.

```
 Android app (Kotlin, Compose) ──Cognito sign-in──► API on EC2 (FastAPI, tools/api.py) ──► S3 (videos, witness results)
   │ CameraX + OpenCV 4.12: fill line, doneness colour, framing         │
   │ ARCore (optional): measures the learner's bowl                     ├─ W0  YouTube captions
   │ on-device speech: voice commands                                   ├─ W4  Sarvam Saaras v3: speech, Hindi/English code-mix
   └─ /live/voice WebSocket: voice companion*                           ├─ W7  OpenCV metrology: spoon, cup and bowl sizes, fill, pan colour
                                                                        ├─ Orchestrator: fuses the witnesses into a Recipe Graph
                                                                        │    (rules first, then Amazon Nova 2 Lite on Bedrock, text only)
                                                                        ├─ Nova finalize: after mom's answers, one checked rewrite
                                                                        └─ Amazon Polly (Kajal): steps and questions read aloud
```

\* The voice companion runs on **Gemini Live** (native audio) from the server. Nova 2 Sonic, the first choice, isn't offered in Sydney and the organisers' AWS policy blocks every other region, so the server skips it. If Gemini can't be reached, live mode falls back to on-device speech. The camera checks run on the phone either way.

Each **witness** reads the same video independently and leaves timestamped evidence. The orchestrator keeps what the witnesses agree on, measures what it can, and turns disagreements into questions for mom. Every model output is checked before it reaches the recipe. Nova's quotes must appear in mom's own words, her amounts always win, and the graph must validate against [`schemas/recipe_graph.schema.json`](schemas/recipe_graph.schema.json). If a check fails, the rule-built recipe stands.

The full design includes more witnesses than are switched on in the demo: TwelveLabs Pegasus 1.5 and Marengo 3.0, Nova 2 video, Deepgram, Amazon Transcribe, and Whisper on SageMaker. All of these are in the code behind settings, and the account's Bedrock quota decided what runs live. [docs/ai.md](docs/ai.md) says what is switched on and why.

## Tested

| What | Result |
|---|---|
| Python (`tools services eval`) | 839 passed, 0 failed; ruff clean |
| Android JVM tests (`:app:testDebugUnitTest`) | 62 passed (vision on desktop OpenCV, live-mode replay, voice commands, kitchen amounts) |
| Offline fixtures (`python -m andaaz_eval`) | 5/5 dishes, ingredient recall 1.00, amounts 0.96 |
| 19 real YouTube cooking videos ([docs/youtube-suites.md](docs/youtube-suites.md)) | no crashes, every graph valid. With captions only (no cloud), chai comes out fully right (recall 1.00, precision 1.00, amounts 0.86, order 1.00). Videos with music-only captions need the speech models |
| What the phone receives, 24 graphs | every graph serves, scales, has one spoken line per step and passes the live-mode field checks |
| Live mode replayed on 1,896 real frames | framing guidance, spoken answers, pause and resume, and Devanagari commands work. The "mom's colour" call is too strict on real footage (logged for a fix) |
| On real AWS | sign-in, upload, Sarvam speech (near word-perfect on a real video), Nova text-only enrichment, Nova finalize, Polly voice |

## Run it

Python 3.12 with [uv](https://docs.astral.sh/uv/):

```bash
uv sync
PYTHONUTF8=1 uv run pytest tools services eval -q        # tests
uv run uvicorn tools.api:app --port 8000                  # API; ANDAAZ_API_MODE=mock|offline|live
uv run python -m andaaz_eval                              # offline fixture scores
uv run python -m andaaz_eval.fetch                        # download the YouTube test videos (~700 MB, gitignored)
uv run python -m andaaz_eval.ingest_suite                 # ...then score the pipeline on them
```

Android (JDK 17 or newer; Android Studio's bundled JDK works), from `android/`:

```bash
./gradlew :app:testDebugUnitTest
./gradlew :app:installDebug                                # talks to localhost:8000 (adb reverse tcp:8000 tcp:8000)
./gradlew :app:installDebug -Pandaaz.api=http://<server>:8000 -Pandaaz.cognitoClient=<app-client-id>
```

Settings live in `.env` (copy [.env.example](.env.example)); keys never go in git. Deploying: [infra/README.md](infra/README.md).

## Repository

| Path | What |
|---|---|
| `services/capture` | Preprocessing (ffmpeg, yt-dlp) and the witnesses |
| `services/agents/capture_orchestrator` | Fusion, the Recipe Graph builder, mom's questions, Nova finalize, the verifier |
| `services/common`, `services/catalog`, `services/ml/metrology` | Models, scaling, Bedrock and Polly clients, the ingredient catalog (Indian-language synonyms), OpenCV metrology |
| `tools/api.py`, `tools/live_voice.py` | The REST API and the live voice companion |
| `android/` | The app: mom's side, the learner's side, live mode (`vision/`, `live/`, `voice/`) |
| `eval/` | Labels, fixtures, scorers and the YouTube test suites |
| `schemas/`, `db/seeds/` | The Recipe Graph and live-protocol schemas; units, ingredients, techniques and dishes |
| `infra/` | CloudFormation stack and the code packager |
| `docs/` | Design and decisions; start with [ai.md](docs/ai.md) and [architecture.md](docs/architecture.md) |

[AGENTS.md](AGENTS.md) is the working log between the two halves of the team: who owns what, the contract between the recipe side and the learner side, and each side's status.

## Docs

| Doc | What's in it |
|---|---|
| [ai.md](docs/ai.md) | Every AI piece, where it runs, what is on in the demo, measurements |
| [youtube-suites.md](docs/youtube-suites.md) | The three test suites on real videos and their results |
| [architecture.md](docs/architecture.md) | System diagram, the capture, classic and live flows |
| [capture-engine.md](docs/capture-engine.md) | Witnesses, the orchestrator, the verifier |
| [mom-ux.md](docs/mom-ux.md) / [learner-ux.md](docs/learner-ux.md) | The two sides' UX rules |
| [perception-spec.md](docs/perception-spec.md) | On-device perception: fill line, doneness, framing |
| [learner-bowl-ai.md](docs/learner-bowl-ai.md) | Measuring the learner's bowl (ARCore, multi-view, SAM prototype) |
| [api-contract.md](docs/api-contract.md) | REST endpoints and the live WebSocket protocol |
| [share-links.md](docs/share-links.md) | Sharing a recipe as a link: private recipes, share links, accept flow, sign-up (branch `claude/share-links-plan`, live on the server, not yet merged to main). Every account also sees two sample recipes: Black tea and Authentic German Potato Salad |
| [PLAN.md](docs/PLAN.md), [tech-stack.md](docs/tech-stack.md), [model-selection.md](docs/model-selection.md) | The original plan and model research (the full design, beyond what is deployed) |

## Known limits

- Without cloud speech, only videos with spoken captions produce a recipe. Offline recipes tend to merge into one step, and a dish the catalog doesn't know is titled "Untitled recipe".
- Live mode's "that's mom's colour" needs a looser threshold on real footage. The rim finder can lock onto a reflection in close overhead shots.
- Voice commands still mishear a few phrases ("stop the timer" ends the session). The full list is in `eval/live/voice_commands.tsv`.
- Nova 2 Sonic isn't offered in Sydney, and the hackathon account can't use any other region, so the live voice companion runs on Gemini Live (free tier, so heavy use can hit its rate limit; live mode then falls back to on-device speech).
- Share links are plain `http://` links, so on Android 12 and newer a tapped link opens the browser page first; tap **Open in Andaaz** there. Verified app links need HTTPS, which is not set up yet.
- The APK is a debug-signed sideload build (not on the Play Store), so Android shows an "unknown app" warning when installing.

## Team

### [@parthsharma365628](https://github.com/parthsharma365628) — Parth Sharma · team lead, demo and video

Led the team, set priorities across the two halves of the app, and made the demo and the demo video. Built most of the Android app and took the product from a local prototype to a working app on AWS.

- **Mom's side of the app:** recording with heads-up tips and a level guide, live questions while she cooks, the final-dish photo, voice answers to follow-up questions (hold to talk, routed to the question on screen), and the recipe card read aloud.
- **Learner's side:** the family recipe list, the classic recipe with servings scaling, Get Ready, and the live cooking mode with step card, timers, and mom's stills and clips.
- **Mom's UX spec** (`docs/mom-ux.md`): no ml or grams on her side, at most three questions, and nothing she has to configure. It is wired into the plan, the API and the schemas.
- **Measuring the learner's bowl:** fill-level calibration on a weighed katori (within ~10 % from 41 to 176 ml), the hybrid multi-view ARCore + OpenCV silhouette scan, and the SAM 2.1 laptop bowl-scan prototype, tried on real bowls.
- **App on AWS:** Cognito sign-in written directly against Cognito (no Amplify), with token refresh; Polly Kajal step audio; question pictures taken from mom's own video; and a processing progress bar.
- **Recipe side:** Nova finalize, one checked Nova 2 Lite rewrite of the recipe after mom's last answer (quotes must be her words, her amounts win, the graph must validate). Also recipe pages sent from the phone's in-app browser, and amounts written the way a cook says them ("1½ tsp", "2½ cups").
- **Deploy and test:** brought up the live `andaaz` stack in Sydney (IAM roles, SSM access, the Nova text-only policy) and tested the full flow end to end on a OnePlus 9R.
- The design brief, UI theme mock-ups and the first test report.

### [@PraptiPatra](https://github.com/PraptiPatra) — Prapti Patra · the core idea, live camera checks

Came up with the core idea of Andaaz: mom never measures, so learn her recipe from the way she cooks, and give it to someone far from home in a form they can actually follow.

- **On-device live checks** (`android/.../vision/`): rim tracking for the pan and the katori, the fill line drawn on the learner's bowl, and framing and quality guidance ("I can't see the pan", "keep the phone still", too dark, glare, blurry).
- **Doneness by colour:** compares the pan with mom's "done" colour using CIEDE2000, with a time gate (never "done" too early), an overshoot warning ("getting darker than mom's") and the colour swatch on screen. It matches the Python metrology.
- **Surround white balance:** colour is measured against the counter around the pan, not the food, so different kitchens and lighting give the same colour. Built for both the recipe pipeline and the phone, and made part of the contract between the two sides.
- The first replay tests for the live checks on frames from a real phone.
- Her commits: [`c6f75a9`](../../commit/c6f75a9) (on-device OpenCV live checks), [`32793b2`](../../commit/32793b2) and [`d64b187`](../../commit/d64b187) (surround white balance), through PRs #4 and #5. They were made in Claude Code on the web, which recorded the commit author as "Claude", so GitHub lists them under that account rather than hers. The work is hers.

### [@ananttheacharya](https://github.com/ananttheacharya) — Anant Acharya · capture pipeline, contracts, integration

Designed how a video becomes a recipe and wrote the pipeline that does it, and kept the two halves of the team integrated.

- **Plan, tech stack and contracts:** `docs/PLAN.md`, `docs/tech-stack.md`, model selection, the Recipe Graph schema, the API contract and the live WebSocket protocol, and AGENTS.md as the working log between the two sides.
- **Capture pipeline** (`services/`): preprocessing (stabilise, keyframes, audio chunks, yt-dlp), the witnesses (captions, speech, video, metrology), ASR fusion, and the orchestrator. The orchestrator fuses evidence into ingredients, amounts and steps, turns disagreements into at most three questions for mom, and rebuilds the recipe from her spoken answers. A verifier checks every graph.
- **Ingestion:** narration and captions understanding (dish detection, "show vs add", step coalescing, Hinglish and Devanagari words), and paste-a-link for YouTube and recipe websites. On the labelled chai video this reaches recall 1.00, precision 1.00 and order 1.00.
- **Live voice companion:** `/live/voice` over WebSocket with Nova 2 Sonic or Gemini Live and fallbacks, grounded in mom's recipe, plus the Android `LiveVoice` client.
- **Android:** the OpenCV 4.12 upgrade (the app runs on 16 KB page-size phones), and the restyle from the design canvas: light and dark, the welcome, kitchen and recipe screens, per-step ingredient chips, Mom's recording to watch or listen to, and the logo.
- **Catalog and metrology:** units, ingredients with Indian-language synonyms, techniques and dishes, and the metrology package.
- **Testing:** the YouTube test suites (`docs/youtube-suites.md`): ingestion on 19 real videos, what the phone receives, and live mode replayed on 1,896 real frames with a 55-line voice corpus. Plus fixes for what they found (grams in mom's questions, silent blank recipes).
- **Integration:** reviewed every branch and ran the mega-merges (#6, #11, #15, #18) keeping everyone's authorship; did the secrets check and the public-repo clean-up; wrote this README; published the v1.0.0 release.

### [@MadhavBansal-hq](https://github.com/MadhavBansal-hq) — Madhav Bansal · AWS, speech and voice

Put Andaaz on real AWS and made speech, voice and recipe-building work on it.

- **AWS stack as code** (`infra/`): CloudFormation for the EC2 API server (systemd, swap, Elastic IP), the Cognito user pool and Android client, the S3 media bucket, IAM roles and the Sarvam key in Secrets Manager. Also the packager that ships the code to the server.
- **Speech:** Sarvam Saaras v3 as the live speech witness (near word-perfect on a real Hindi/English video), Whisper on SageMaker serverless, and Amazon Transcribe with custom vocabularies built from the ingredient catalog.
- **Voice:** the Amazon Polly (Kajal) route that reads every step and question aloud (`/recipes/{id}/voice`).
- **Bedrock on a tight quota:** `ANDAAZ_NOVA_TEXT_ONLY`, Nova enrichment from the transcript only in about 3 calls per recipe instead of 17, and an AWS demo mode that runs without Bedrock. He also found and fixed the AWS-profile bug that had silently turned Nova off on the server.
- **Recipe quality from real transcripts:** kitchen rounding, spoon-to-cup promotion, the servings=36 fix, and fixes for outro words ("bell icon" → jaggery), dish plurals, serving suggestions and doubled quantities, each with a regression test.
- **Evaluation:** the `andaaz_eval` fixture harness with witness ablations, the voice eval on real AWS, and a full-repo consistency sweep.

AI coding tools: Claude Code wrote much of the code and docs alongside the team (commits marked `Co-Authored-By: Claude`).
