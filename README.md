# Andaaz

> *"Namak? Bas andaaz se."* Mom never measures. Andaaz learns her recipes anyway.

Andaaz turns a phone video of mom cooking and talking (Hindi, Hinglish, English and other Indian languages) into a structured recipe: ingredients with real amounts, steps with times and heat, and the colour the food should reach. Someone far from home then cooks it from their own phone, either from the written recipe or in **live mode**, where the camera and voice follow along step by step.

Built for **Bharat Builds: Winter Hacks** (WeMakeDevs × AWS, 17–20 Dec 2026).

## What it does

**Mom's side.** Mom props the phone up and cooks as she always does, talking as she goes, or pastes a YouTube, Instagram or recipe-website link. She never sees ml or grams. When the recording is processed she gets at most three short questions about anything unclear ("Was that a small teaspoon or a big tablespoon?"), and answers by voice.

**The learner's side.**
- **The recipe:** the ingredient list with amounts in kitchen units, scaled to any number of people (spices scale more gently than flour), steps with times and heat, and Mom's own recording to **watch** or just **listen** to.
- **Live mode:** the phone is propped by the stove. Each step shows the ingredients it uses, to tick off by hand. The camera, using OpenCV on the phone, draws mom's fill line on your bowl, compares the pan's colour with mom's "done" colour, and asks you to fix the framing when it can't see. Voice commands work hands-free in English, Hinglish and Hindi ("agla step", "ruko", "kitna namak?").

## Architecture (as deployed)

Everything runs in AWS **ap-southeast-2 (Sydney)**, from one CloudFormation stack ([infra/](infra/README.md)).

```
 Android app (Kotlin, Compose) ──Cognito sign-in──► API on EC2 (FastAPI, tools/api.py) ──► S3 (videos, witness results)
   │ CameraX + OpenCV 4.12: fill line, doneness colour, framing         │
   │ ARCore (optional): measures the learner's bowl                     ├─ W0  YouTube captions
   │ on-device speech: voice commands                                   ├─ W4  Sarvam Saaras v3: speech, Hindi/English code-mix
   └─ /live/voice WebSocket: voice companion                            ├─ W7  OpenCV metrology: spoon, cup and bowl sizes, fill, pan colour
                                                                        ├─ Orchestrator: fuses the witnesses into a Recipe Graph
                                                                        │    (rules first, then Amazon Nova 2 Lite on Bedrock, text only)
                                                                        ├─ Nova finalize: after mom's answers, one checked rewrite
                                                                        └─ Amazon Polly (Kajal): steps and questions read aloud
```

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
| [PLAN.md](docs/PLAN.md), [tech-stack.md](docs/tech-stack.md), [model-selection.md](docs/model-selection.md) | The original plan and model research (the full design, beyond what is deployed) |

## Known limits

- Without cloud speech, only videos with spoken captions produce a recipe. Offline recipes tend to merge into one step, and a dish the catalog doesn't know is titled "Untitled recipe".
- Live mode's "that's mom's colour" needs a looser threshold on real footage. The rim finder can lock onto a reflection in close overhead shots.
- Voice commands still mishear a few phrases ("stop the timer" ends the session). The full list is in `eval/live/voice_commands.tsv`.
- Nova 2 Sonic (the live voice engine) isn't offered in Sydney, so the companion falls back to on-device speech. Gemini Live works with a key.

## Team

| Who | Role and contributions |
|---|---|
| [@parthsharma365628](https://github.com/parthsharma365628) (Parth Sharma) | **Team lead; made the demo and the demo video.** Built most of the Android app: mom's side (recording, heads-up tips, follow-up questions, recipe card) and the learner's side (classic recipe, live cooking mode). Wrote mom's UX spec (no ml or grams on her side, at most three questions, voice answers). Built recipe scaling in the app, fill-level calibration on a weighed katori, the hybrid multi-view ARCore bowl scan and the SAM 2.1 laptop bowl-scan prototype. Added Cognito sign-in on the phone, Polly step playback, question frames from mom's video and the processing progress bar. On the recipe side: Nova finalize (one checked Nova 2 Lite rewrite after mom's answers), recipe-page imports from the in-app browser, and amounts written the way a cook says them ("1½ tsp", "2½ cups"). Deployed and ran the live AWS stack and tested the full flow on a real phone. |
| [@PraptiPatra](https://github.com/PraptiPatra) (Prapti Patra) | **Came up with the core idea of Andaaz:** turning mom's unmeasured, by-eye cooking into a recipe someone far from home can actually follow. Built the on-device OpenCV live checks: rim tracking, the fill line drawn on the learner's bowl, the doneness colour comparison against mom's (CIEDE2000 with a time gate and an overshoot warning), and framing guidance. Added surround white balance (measuring colour against the counter around the pan, not the food) on both the recipe pipeline and the phone. |
| [@ananttheacharya](https://github.com/ananttheacharya) (Anant Acharya) | Wrote the plan, the tech stack and the contracts between the two halves (Recipe Graph schema, API, live protocol). Built the capture pipeline: the witnesses, ASR fusion, the orchestrator that turns evidence into a Recipe Graph and mom's questions, and the verifier. Built narration and captions ingestion and paste-a-link for YouTube and recipe pages. Built the `/live/voice` companion (Nova 2 Sonic or Gemini Live, with fallback) and the Android `LiveVoice` client. Upgraded OpenCV to 4.12 so the app runs on 16 KB page-size phones. Owned the culinary catalog (Indian-language synonyms) and metrology. Built the YouTube test suites (ingestion, output and live-mode replay on real footage) and fixed what they found. Ran the integration merges, and restyled the app from the design canvas, including the logo. |
| [@MadhavBansal-hq](https://github.com/MadhavBansal-hq) (Madhav Bansal) | Built the AWS stack as CloudFormation: EC2 API server, Cognito user pool, S3 media bucket, IAM roles and Secrets Manager. Wired in Sarvam Saaras v3 speech, Nova text-only enrichment within the Bedrock quota, Amazon Polly (Kajal) voice lines, Whisper on SageMaker serverless and Transcribe custom vocabularies. Found and fixed the AWS-profile bug that silently turned Nova off on EC2. Added kitchen rounding, spoon-to-cup promotion and the servings fix, plus a run of fixes from real transcripts (outro words, dish plurals, serving suggestions, doubled quantities). Built the `andaaz_eval` fixture and voice eval harnesses, and did a full-repo consistency sweep. |

AI coding tools: Claude Code wrote much of the code and docs alongside the team (commits marked `Co-Authored-By: Claude`).
