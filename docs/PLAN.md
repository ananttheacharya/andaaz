# Andaaz — Plan (v5, Dec 17 2026: adds the Jev decision layer)

> AWS-native Deep Capture + Live perception companion. Source of truth for scope; change via PR.


## Context

**Bharat Builds Winter Hacks.** Dec 17, 8 AM to Dec 20, midnight IST.
- **Judges see:** a 3-minute video, a public repo and a writeup.
- **Criteria:** idea, **built on AWS**, design, and "does it work".
- **Theme:** winter and festive cooking away from home.
- **Dishes:** gajar ka halwa is the hero dish; masala chai is the fast dev fixture.

**Product.**
- **Capture.** Mom records a shaky, odd-angle video while cooking and talking in Hinglish, Kannada, etc. The system understands every ingredient (including packet labels), quantity, technique, step, timing and doneness cue. The output is a verified **Recipe Graph** (JSON/YAML plus a step DAG).
- **Classic mode:** ingredients, quantities and steps.
- **Live mode:** the camera measures your bowls (ARCore, MediaPipe and OpenCV), tracks what you're doing, compares it with mom's reference moments and speaks up when something is wrong.

**Decisions so far.**
- **All video analysis and transcription on AWS** (Bedrock, SageMaker AI and AWS Marketplace models). Agents run on Strands + AgentCore.
- **Jev (TypeSafe AI) is the decision layer.** It classifies and gates, deciding which model to call, whether to escalate and whether to speak. It never sees video or audio and never generates text, so the AWS-only rule for video and transcription still holds.
- No AWS account yet, so setup is Day 0. Don't use the `lear-deploy` profile.
- Team of 3–4. Product name: **Andaaz**.

## Model and platform selection: best on AWS for this job (verified in AWS and vendor docs)

### Video analysis

| Role | Pick | Why | Facts |
|---|---|---|---|
| **Primary video witness** | **TwelveLabs Pegasus 1.5** (Bedrock) | A purpose-built video-language model. **`time_based_metadata` mode returns timestamped segments with our own field definitions.** JSON-schema output can include a `timestamp` type. **`start_time`/`end_time` clip analysis** gives a native "look closer" tool. `prompt_v2` can attach reference images. | `us.` or `global.twelvelabs.pegasus-1-5-v1:0` (cross-Region only). Up to **2 hours / <2 GB** via S3; the bucket must be in the calling Region. Max output 98,304 tokens. Billed through Marketplace. Pegasus 1.2 costs about $0.03 per minute of video. |
| **Second video witness, and live fast tier** | **Amazon Nova 2 Lite** (Bedrock) | Native **video** + image input, fast and cheap. A different model family gives independent errors. | `global.` or `us.amazon.nova-2-lite-v1:0`. Client tool calling works, but there's no structured-output mode, so JSON is forced through a single required tool. |
| **Moment search and step localisation** | **TwelveLabs Marengo Embed 3.0** (Bedrock) | One embedding space for video, audio and transcript. `find_moments("adds sugar")` points the orchestrator at the right clip. In live mode it matches the user's frames to mom's step clips. | `us.twelvelabs.marengo-embed-3-0-v1:0`, us-east-1. 512-d. Up to 4 hours / 6 GB, 36 languages. Async for video, sync for text and image. |
| **Reasoning brain** (orchestrator, critic, deep frame inspection, live judgments) | **GPT-6.3 Astra** (Bedrock) | Strongest reasoning; 1.05M context. On Bedrock it takes **text and image only**, so it reasons over witness outputs and high-res frames rather than raw video. | `us.` or `global.openai.gpt-6.3-astra`. $8 / $40 per 1M tokens. Calls over 272K input tokens pay 2×, so we guard at 200K. Strict JSON schema on Converse. |
| **AWS-native structural pass** (P1) | **Bedrock Data Automation**, video | Chapter segmentation, scene summaries, **text-in-video** (packet labels), and open-set object boxes with chapter-level custom blueprint fields. Cheap at about $0.05/min. | Standard plus custom video blueprints. |
| **Geometry and measurement** | **SageMaker AI** custom container: **SAM 3** + **Depth Anything 3** (+ YAMNet) | Language models can't measure volumes. Text-prompted segmentation and tracking (katori, spoon, kadhai, grated carrot) plus multi-view depth and camera poses from the **shaky video** give metric container sizes and fill volumes. The parallax from shaking actually helps. | Async endpoint on a g6/g5 GPU; a CPU fallback is fine for offline capture. |

### Transcription

| Rank | Pick | Strength | Facts |
|---|---|---|---|
| 1 | **Sarvam Saaras v3** (SageMaker, AWS Marketplace) | The Indic specialist: 22 Indian languages + English, a **`codemix` mode** for Hinglish and Kanglish, word timestamps | Real-time endpoint takes ≤30 s per request, so we chunk at VAD boundaries; longer audio uses streaming. No batch transform or diarization on SageMaker. About $4/hr software on ml.g6e.\*, plus infrastructure. |
| 2 | **Deepgram Nova-3 Multilingual** (SageMaker, AWS Marketplace) | hi, kn, mr, ta and te supported. Word timestamps + confidence, diarization included in batch, and **keyterm prompting** (we feed it our ingredient lexicon: jeera, hing, khoya…) | $0.31 per audio-hour license + ml.g6.2xlarge (~$1.2/hr). Synchronous `InvokeEndpoint` ≤25 MB, so we chunk. |
| 3 | **Amazon Transcribe** (managed, no GPU) | Always available, with word timestamps + confidence and diarization. hi-IN has multi-language ID, custom vocabulary and a custom language model. kn-IN/mr-IN take a single language + custom vocabulary. | Batch for capture, streaming for live. Our fallback when there's no GPU quota. |
| — | Whisper large-v3 / v3-turbo (JumpStart `huggingface-asr-whisper-large-v3[-turbo]`) | Optional 4th witness; weaker on Indic code-mix | — |

**Not used:**
- **Voxtral on Bedrock:** now legacy; audio is reportedly refused.
- **Nova 2 Sonic for transcription:** it's speech-to-speech and isn't a transcription service.
- **Wispr Flow:** not on AWS, and the API is enterprise-gated.

The **winner per language** is decided by a Day 0–1 bake-off on mom's own audio (WER/CER), because public Indic benchmarks are inconclusive.

### Decision layer: routing, gating and classification

| Role | Pick | Why | Facts |
|---|---|---|---|
| **Classifier between models, plus yes/no gates** | **Jev** (TypeSafe AI "System One" decision model) | Typed answers with **calibrated confidence**: `choice` (pick one option), `score` (ordered scale), `noul` (calibrated yes/no). Several questions go in one parallel call. Reported latency is about 70–500 ms, which costs much less than asking Astra "which model should handle this?". | **Not on Bedrock**: an external HTTPS API with a Bearer key (`jv_live_…`), and no InvokeModel/Converse. **Text only**: the input is a `state` string, so we pass it perception events and witness JSON, never frames. Priced per input token, with free output. The endpoint and schema differ between community sources (`jevai.info/v1/systemone` vs `jevtypesafeai.com/api/v1/decide`), so spike 8 checks them against the official docs. |

**How we call it.**
- A single `services/common/router.py` wraps Jev. The key lives in Secrets Manager and the client timeout is 800 ms.
- Every Jev call has a **fallback**: on timeout, error or confidence below the floor, Nova 2 Lite answers the same question through a forced tool. If that also fails, a static rule applies (the strongest tier, or "don't speak").
- Each decision is logged to the cost ledger (question, answer, confidence, latency, the model it chose) so routing accuracy and savings go into the eval.
- In agents it's a Strands tool (`decide`) exposed through AgentCore Gateway. The Bedrock router calls it directly before Converse.

**Where it decides.**

| # | Decision point | Jev questions | Effect |
|---|---|---|---|
| J1 | **Bedrock tier router** (`bedrock.py`) for every non-pinned LLM call | `tier: choice[nova-lite, astra-low, astra-xhigh]`, `complexity: score` | Easy extractions and rewrites go to Nova 2 Lite; only hard reasoning pays Astra prices. Calls that need strict JSON-schema output (the graph, patches) stay pinned to Astra. |
| J2 | **Live event triage** (on every on-device event) | `needs_cloud: noul`, `route: choice[local_only, nova_check, marengo_localise, astra_diagnose]` | Most POUR/STIR events are settled by local metrology and never leave the phone. Cloud calls drop, and so does latency. |
| J3 | **Intervention gate** (before the policy speaks) | `speak: noul`, `severity: score[info, nudge, warn, stop]` | Runs on top of the hysteresis and cooldown rules, to cut false alarms. |
| J4 | **Live voice question routing** | `intent: choice[step_nav, repeat_mom, quantity, substitution, diagnosis, chit_chat]` | Navigation and "repeat mom" are served from pre-synthesised Polly lines with no LLM call. Quantity questions go to catalog plus Nova. Diagnosis goes to Astra. |
| J5 | **Capture: per-field escalation** in the orchestrator | `escalate: choice[accept, inspect_clip, second_opinion, measure, ask_mom]` | Picks the cheapest tool that will resolve a low-confidence field, instead of Astra looping over every tool. |
| J6 | **Capture: ASR chunk → witness weighting** | `lang_mix: choice[hi, kn, hinglish, kanglish, en, other]`, `keyterm_dense: noul` | Sets the per-chunk fusion weights for Saaras, Deepgram and Transcribe. |
| J7 | **Mom's answer classification** (Pass 4) | `answer_kind: choice[confirm, correct_value, correct_order, unsure]` | `confirm` and `unsure` skip the Astra JSON patch. |

J1–J3 are **P0**, because they drive live latency and cost. J4 is P0 for live voice. J5–J7 are **P1**.

### Region

Run in **us-east-1, a single region**:
- Pegasus 1.5 through the `us.` profile, with the S3 bucket in the calling Region.
- Marengo 3.0.
- Nova 2 Lite, Astra, AgentCore, Transcribe for Indian languages, Polly, Aurora.
- The best SageMaker GPU stock, and Nova 2 Sonic if we use it later.

Live mode pays about 250 ms extra round trip from India, which is acceptable against 1–2 s model latency. The live runtime can move to Mumbai after the hackathon.

## 1. Deep Capture engine

**Approach.** Upload time doesn't matter, so we trade compute for accuracy. Independent witnesses feed an orchestrator, then an adversarial verifier runs, then mom confirms. Every field carries evidence (witness, timestamp, frame).

**Pass 0: Preprocess.** A Step Functions task in a Lambda container with ffmpeg:
1. Join the clips and extract 16 kHz mono FLAC.
2. Produce a **stabilised** 720p copy (vidstab, two-pass) for the video models, and keep the **raw** original for geometry.
3. Use VAD to split the audio into ≤30 s chunks.
4. Segment by motion and speech.
5. Score each frame for sharpness and exposure, for picking reference frames.
6. Cache everything by content hash, so re-runs never repay for witnesses.

**Pass 1: Witnesses.** These run in a Step Functions Parallel state and each writes timestamped JSON to S3.

| # | Witness | Output |
|---|---|---|
| W1 | Pegasus 1.5, `time_based_metadata` | `segment_definitions` for `ingredient_add{ingredient, form, container, amount_spoken, amount_visual}`, `technique{name, heat, intensity}`, `state_change{what, cue}`, `utensil_use`, `label_text`, and `tip{quote}`, each a timestamped segment |
| W2 | Pegasus 1.5, general + JSON schema | Whole-video recipe hypothesis: dish, ingredients, ordered steps, done-cues |
| W3 | Nova 2 Lite, 30–60 s clips | Independent action timeline and ingredient sightings |
| W4–W6 | Saaras (codemix), Deepgram Nova-3 (keyterms), Transcribe | Word lattices with timestamps and confidence |
| W7 | SageMaker geometry: SAM 3 + DA3 at W1 `ingredient_add` and `technique` timestamps | Container diameter, height and capacity; **fill volume per addition**; chop/grate piece-size distribution; pan Lab colour trajectory per step; YAMNet events (whistle count, sizzle) |
| W8 | Marengo 3.0 | Clip embeddings into a moment index |
| W9 (P1) | BDA video | Chapters, on-screen text, object boxes |

**Pass 2: Orchestrator.** A Strands Agent on Astra, reasoning `xhigh`, running on AgentCore Runtime.
1. **ASR fusion.** Align W4–W6 word lattices on time and vote word by word, weighted by confidence. Saaras is favoured for Indic words, Deepgram for keyterms and English. Conflicts are resolved with W1 and W2 visual context.
2. **Timeline merge.** All witnesses go onto one time axis.
3. **Quantity resolution per ingredient.** Combine:
   - The spoken andaaz, mapped through the unit ontology.
   - The W7 fill volume.
   - The W1 visual amount.
   - Dish priors.

   A density-aware ml→g conversion follows. Each result is {value, range, confidence, method}.
4. **Tools**, exposed through AgentCore Gateway as MCP:
   - `inspect_clip(t0,t1,question|schema)`: Pegasus clip mode, the native video "look closer".
   - `second_opinion(t0,t1,q)`: Nova 2 Lite.
   - `inspect_frames(ts[],q)`: Astra on high-res stills, for packet labels and texture.
   - `find_moments(text)`: Marengo.
   - `measure(t,object)`: W7.
   - `transcript_window`.
   - `catalog_lookup`, `convert`, `dish_priors`, `add_question`.
   - `decide`: Jev (J5 escalation, J6 ASR weighting).
5. It loops until every field is confident or has become a question. P1: Jev J5 picks the next tool for each low-confidence field.

**Pass 3: Verifier.** An independent agent that tries to falsify each claim using clip windows, e.g. "sugar before the milk reduced? check 05:10–06:20". It uses Pegasus and Nova, with Astra adjudicating. The critical extraction also runs twice for self-consistency, and the results are diffed. Disagreements turn into fixes or questions.

**Pass 4: Mom confirms.** Up to 3 prioritised questions (skipping anything she already answered while recording), each with a large still frame; tapping it plays the clip. See [mom-ux.md](mom-ux.md). Her voice answers go through Transcribe, then an Astra JSON patch. Status becomes `verified_by_author`.

**Outputs.**
- The Recipe Graph (schema-validated JSON, YAML, Mermaid DAG).
- Reference assets: start and done frames per step, portion crops, mom's per-step voice clips.
- The compiled **per-step `checks`**: the monitoring program for live mode.
- Stored in S3 (versioned) and Aurora.

**Cost.** About $3–5 for a 15-minute video, plus GPU endpoint hours. Endpoints are created at the start of a capture and deleted after 15 minutes idle.

**YouTube import** (P1). yt-dlp feeds the same engine, with captions as an extra ASR witness.

## 2. Recipe Graph (`schemas/recipe_graph.schema.json`, the source of truth → pydantic + Kotlin codegen)

- **meta:** dish_ref, festival_tags, author{relation}, languages, servings_base, source, status, confidence.
- **ingredients[]:** catalog_ref, name/native, said_as, quantity{value, unit, ml, g, range, confidence, method: speech|geometry|vision|prior|author}, prep{cut, size_mm}, evidence[].
- **equipment[]:** measured capacity and diameter.
- **steps[]:** kind, instruction/native, mom_quote, mom_clip, t[start,end], duration{expected, range}, heat, inputs/outputs (intermediates), techniques, done_when{visual, audio, color_ref_lab, time}, reference{start, done, portion, texture}, checks[{kind: portion|cut_size|doneness|order|timing|heat, target, tolerance, severity}].
- **edges[]:** sequence|parallel_ok|waits_for.
- **open_questions[]**
- **provenance:** witnesses, model IDs, cost.

## 3. Live mode: perception tier

**On-device** (Android perception SDK, free, 10–15 fps):
- ARCore planes, raw depth + confidence, pose and intrinsics.
- MediaPipe Hands and Object Detector, with a tracker.
- YAMNet for sizzle, boil, whistle and chop.
- Quality gates.
- An event detector: POUR, ADD, STIR (wrist FFT), CHOP/GRATE, IDLE.
- A recorder for replay and eval.

**Metrology** (`services/ml/metrology`, shared Python geometry, unit-tested on synthetic scenes):
- **Bowl measurement:**
  1. RANSAC rim-ellipse fit.
  2. Scale anchored on the ARCore table plane.
  3. Rim height from confidence-weighted depth.
  4. A per-class shape model.
  5. Result: diameter, capacity and **fill ml** with σ.
- **"Teach me your bowls" calibration:** mom's katori of 180 ml becomes "fill *your* bowl ¾".
- **Doneness:** ΔE2000 against mom's done colour.
- **Cut size** (P1).

**Cloud tiers** (events only, after **Jev triage J2** has decided an event needs the cloud and which tier to use):
- **Nova 2 Lite** (about 1–2 s, a 3–5 s clip plus **mom's reference frame**): ingredient identity, action and doneness confirmation.
- **Marengo** (P1): step localisation.
- **Astra:** diagnosis, recovery advice and Q&A.

**Fusion:**
- A recipe state machine with mom's durations as a time prior.
- Evaluators:
  - **Portion:** a pre-emptive "show me", ±20% for salt, sugar and chilli and ±40% for bulk ingredients.
  - **Doneness.**
  - **Order/missing.**
  - **Timing.**
- Policy: severity levels, at least 6 s between interventions, a 20 s cooldown per check, hysteresis, and the **Jev speak gate (J3)** as a final check.

**Live runtime** (AgentCore Runtime WebSocket, Cognito JWT; binary payloads chunked to 28 KB or less; reconnects when the 60-minute stream limit hits):
- Transcribe streaming for voice commands and questions, with **Jev intent routing (J4)**.
- Polly Kajal for Hinglish speech. Step lines are pre-synthesised.
- A Strands agent on Astra for Q&A and judgments, with Gateway tools and Memory (calibrated utensils, preferences, past mistakes).
- Stretch: Nova 2 Sonic speech-to-speech.
- A replay tool feeds recorded sessions through the same WebSocket.

## 4. Platform and database (AWS)

**AWS services:**
- Cognito for users and families.
- S3 for media, versioned recipe JSON/YAML and assets.
- API Gateway plus Lambda for REST.
- Step Functions plus EventBridge for the capture pipeline.
- AgentCore Runtime (capture-orchestrator, verifier, live-companion), Gateway, Memory and Observability.
- Bedrock: Pegasus, Marengo, Nova 2 Lite, Astra, BDA.
- Jev (external decision API, via `router.py`); its key is in Secrets Manager.
- SageMaker AI: Saaras, Deepgram, the geometry container.
- Transcribe, Polly, CloudWatch, Budgets, Secrets Manager.

**Aurora PostgreSQL Serverless v2** (Data API, scale-to-0, pgvector):
- **Identity and family:** users, families, family_members.
- **Recipes:** recipes, recipe_versions (graph JSONB), recipe_ingredients, steps, step_edges, step_checks, intermediates, open_questions.
- **Capture provenance:** captures, witness_outputs, assets, cost ledger.
- **Catalogs:**
  - ingredients, with density, sensitivity and synonyms in hi/kn/mr/ta/te.
  - units, the andaaz ontology: katori, chammach, chutki, mutthi… with ml/g ranges.
  - utensils, with shape models.
  - techniques.
  - dishes, with festival tags.
- **Live:** user_utensils, cook_sessions, session_events, interventions.

## Repo layout

```
README.md · docs/{architecture, model-selection, recipe-graph-spec, capture-engine, perception-spec, data-model, api-contract, eval, writeup, demo-script}.md
schemas/                 JSON Schemas + codegen
infra/                   AWS CDK (Python): Cognito, S3, Aurora, API GW+Lambda, Step Functions, SageMaker endpoints (+auto-teardown), IAM, Budgets; AgentCore via starter toolkit
db/                      migrations/*.sql · seeds/*.yaml
services/common/         bedrock.py (Converse/Invoke router: Pegasus, Nova, Astra, Marengo; forced-tool JSON for Nova; retries; token+$ ledger; 272K guard), router.py (Jev decisions J1–J7, Nova fallback, decision ledger), sagemaker.py, db.py, assets.py, quantities.py
services/capture/        preprocess, w1_pegasus_segments, w2_pegasus_recipe, w3_nova_video, w4_saaras, w5_deepgram, w6_transcribe, w7_geometry, w8_marengo, w9_bda, persist
services/agents/capture_orchestrator/   orchestrator + verifier + clarify (Strands)
services/agents/live_companion/         ws app, fusion, state_machine, evaluators, policy, speech
services/ml/metrology/   shared geometry + synthetic tests
services/ml/geometry_container/         SageMaker inference: SAM 3 + Depth Anything 3 + YAMNet
android/perception/ · android/debug-app/  (product UI comes later)
eval/                    ground truth, labels, scorers, ablation runner, report
tools/cli.py             ingest | replay | eval | seed | endpoints up/down
```

## Delivery plan (IST)

**Priorities.**
- **P0:**
  - W0, W1, W2 and W6 (Transcribe), the orchestrator and the mom-question loop, producing a valid Recipe Graph.
  - Live step tracking, bowl metrology with the portion check, doneness, voice.
  - Jev router: J1 tier routing, J2 event triage, J3 speak gate, J4 voice intent.
- **P1:**
  - W3, W4, W5, W7 and W8.
  - Verifier and self-consistency.
  - BDA, cut-size check, YAMNet, YouTube import, Memory.
  - Jev J5–J7 in capture.
  - Live questions while mom records (capture-mode live session, W10 live answers, prompt cut-out). Owner C. See [mom-ux.md](mom-ux.md).
- **P2:**
  - Custom Indian-kitchen detector (trained on SageMaker, exported to TFLite).
  - Nova 2 Sonic voice.
  - pgvector search.

**Owners.** A: capture engine. B: perception (Android + metrology). C: live runtime. D: platform, data, eval and demo.

**Dec 17, today**
- **D:**
  - AWS account, IAM profile `bharat-builds`, us-east-1.
  - Budgets alerts at $50, $150 and $250, and the credits form.
  - Bedrock access: Pegasus 1.5, Marengo 3.0, Nova 2 Lite, Astra.
  - **Marketplace subscriptions:** Sarvam Saaras, Deepgram Nova-3.
  - **Jev API key**, stored in Secrets Manager (`andaaz/jev`).
  - **SageMaker endpoint quota requests:** ml.g6e.xlarge, ml.g6.2xlarge, ml.g6.xlarge.
  - Repo init and CDK skeleton (Cognito, S3, Aurora).
- **Spikes:**
  1. Pegasus 1.5 segmentation on a 3-minute shaky chai clip. Check segment quality, whether it **hears speech**, and latency.
  2. Nova 2 Lite on a video clip.
  3. ASR bake-off on 2 hand-transcribed 2-minute clips (Hindi, Kannada): Transcribe now; Saaras and Deepgram once the endpoints are up.
  4. SAM 3 + DA3 on 20 frames.
  5. Strands + Astra tool calling.
  6. AgentCore WebSocket with a Cognito JWT.
  7. ARCore raw depth on the team's phones.
  8. Jev: confirm the endpoint and schema against the official docs, then run J1/J2 on 50 hand-labelled prompts and events. Measure latency p50/p95, accuracy against labels, and calibration (is low confidence actually wrong?). Pick the confidence floor.
  9. Languages: which of hi/kn/mr/ta/te Polly can voice and streaming Transcribe can hear. Decides pre-recorded prompts and where live questions are off.
- **Freeze schemas v1.**
- **Data (critical path):**
  - Moms record chai plus the hero dish (one Hindi, one Kannada).
  - Bowls measured with water.
  - Scripted-mistake attempt videos, with labels.

**Mom's side UX:** heads-up tips, recording, final dish photo, follow-up picture questions and a read-only recipe card. P0 for B (screens) and D (`PATCH /captures`, final photo upload). Spec: [mom-ux.md](mom-ux.md).

**Dec 18**
- **A:** P0 capture end to end on chai, then the hero dish.
- **B:** perception SDK, recorder, metrology v1 against ground truth.
- **C:** live runtime, state machine, policy, speech, replay, Jev J2–J4.
- **D:** API, seeds, eval scorers, `router.py` + J1 with a decision ledger.

**Dec 19**
- **A:** P1 witnesses, verifier, clarify loop.
- **B:** calibration, overlays, YAMNet.
- **C:** evaluators, Nova and Astra judgments, Memory.
- **All:** full kitchen run, ablation eval #1, product UI integration starts.
- **Evening:** demo footage.

**Dec 20**
- Eval report: ablation table for the writeup.
- Demo video by about 8 PM.
- Writeup: the AWS service map and the AI tools used.
- Make the repo public, **submit by about 10 PM**.

## Verification

**Unit tests:**
- Metrology on synthetic scenes.
- Unit ontology and density conversion.
- ASR fusion on synthetic lattices.
- State machine and policy.
- Schema round-trip.
- Bedrock router with recorded fixtures.
- Jev router: fallback path (timeout → Nova → static rule) and confidence-floor logic, with recorded fixtures.
- `cdk synth`.

**Capture accuracy against mom-verified ground truth** (3–4 videos):
- Ingredient F1 ≥ 0.9.
- Quantity within range ≥ 80%.
- Step order and boundary error in seconds.
- Cue recall.

**Ablation table:** Pegasus-only → + Nova → + ASR ensemble → + geometry → + verifier → + mom answers.

**Routing (Jev):**
- J1/J2 routing accuracy against hand labels ≥ 90%, compared with a Nova-as-classifier baseline.
- LLM $ and live cloud calls per session, with and without Jev.
- Live false alarms with and without the J3 gate.
- Jev p95 latency ≤ 500 ms.

**ASR:** WER and CER per witness and for the fused output, for each language.

**Metrology:** diameter MAE ≤ 1 cm, capacity error ≤ 15%, fill error ≤ 20%.

**Live, on replayed sessions:**
- Mistake recall ≥ 80%.
- False alarms ≤ 1 per 10 minutes.
- Median alert latency ≤ 3 s.

**End to end:**
1. Upload chai.
2. Step Functions goes green and the graph validates.
3. Answer the questions.
4. Run live mode on a phone, calibrate a katori and run a scripted mistake.
5. The spoken alert arrives, and the rows appear in Aurora.

## Key risks

- **Credits vs Marketplace billing.** Pegasus, Sarvam and Deepgram (and possibly Astra) are billed through AWS Marketplace. Promotional credits may not cover Marketplace charges, so check Billing → Credits on Day 0. Fees are small apart from Sarvam's $4/hr software charge, and endpoints auto-delete when idle.
- **GPU quotas on a new account.**
  - Transcribe and Pegasus need no GPU.
  - The geometry container falls back to CPU (offline capture is fine).
  - Saaras and Deepgram join when their quotas land.
- **Pegasus audio understanding is undocumented.** The ASR ensemble covers speech either way; the spike confirms it.
- **Scope is large for 3.5 days.** P0 has a single owner per workstream; P1 and P2 only start once P0 is green.
- **Recordings late.** Collect them today.
- **Jev is outside AWS.** It's an external dependency with community-sourced docs, unpublished limits and no Bedrock credits.
  - Every call has a Nova 2 Lite fallback plus a static rule, so an outage degrades cost and latency, not correctness.
  - It only sees text state, never mom's video or audio.
  - In the writeup, present it as a decision layer *on top of* AWS. All perception, transcription and generation stays on Bedrock and SageMaker.
