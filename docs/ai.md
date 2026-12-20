# AI in Andaaz

_Status as of 20 Dec 2026 (hackathon deadline day). What each AI piece does, where it runs, what is switched on in the AWS demo, and what we measured._

Andaaz turns a mom's cooking video into a **Recipe Graph** (ingredients, amounts, steps, timings, checks), then guides a learner through it on the phone. AI is used in four places:

1. **Recipe side (server):** understanding mom's video: speech, video, measurements, and turning that evidence into a recipe.
2. **Mom's follow-up questions:** reading her spoken answers back into the recipe.
3. **Voice:** reading steps and questions aloud, and the live cooking companion.
4. **Learner side (phone):** camera checks while cooking, and measuring the learner's bowl.

Detailed specs live elsewhere: [model-selection.md](model-selection.md) (why each model), [capture-engine.md](capture-engine.md) (the pipeline), [transcription-handoff.md](transcription-handoff.md) (speech on AWS), [learner-bowl-ai.md](learner-bowl-ai.md) (bowl scan), [mom-ux.md](mom-ux.md) (mom's rules). This page is the map.

---

## 1. What runs in the AWS demo today

Project `<account-id>`, region **ap-southeast-2 (Sydney)**, stack `andaaz` (CloudFormation).

| Piece | Service | State |
|---|---|---|
| API server | EC2 `t3.micro` + 2 GB swap, Elastic IP, port 8000 | Live |
| Sign-in | Amazon Cognito user pool, app client `andaaz-android` | Live, every route except `/health` and `/assets/` needs a token |
| Media and witness results | Amazon S3 (`andaaz-media-…`) | Live |
| Speech to text | **Sarvam Saaras v3** (REST API), key in AWS Secrets Manager | Live, verified on a real video |
| Recipe writing | Offline rule-based builder (`ANDAAZ_API_NO_BEDROCK=1`) | Live, quality is the weak point (see §5) |
| Step and question audio | **Amazon Polly**, voice *Kajal* (neural, en-IN / hi-IN) | Live |
| Video and reasoning models | Amazon Bedrock (Nova 2 Lite / Pro) | **Blocked**: account quotas are 0 (see §6) |
| Whisper fallback | SageMaker serverless endpoint (`EnableWhisper=0`) | Off; deploy and warm before use |

Server mode: `ANDAAZ_API_MOCK=0 ANDAAZ_API_NO_BEDROCK=1 ANDAAZ_ENABLE_SAARAS=1 ANDAAZ_ENABLE_POLLY=1`.

---

## 2. Recipe side: from video to Recipe Graph

The pipeline is built around **witnesses**: independent readers of the same video, each producing time-stamped evidence. The orchestrator fuses them into one graph and asks mom only about what the witnesses disagree on or missed.

```
video ─► preprocess (ffmpeg: stabilise, 720p, audio chunks ≤30 s, keyframes)
      ─► witnesses (in parallel) ─► fuse + build Recipe Graph ─► validate ─► open questions for mom
```

### Witnesses

| ID | What it reads | Model / service | In the AWS demo |
|---|---|---|---|
| W0 | YouTube captions (WebVTT/SRT) | Parser | On (when captions exist) |
| W1 / W2 | Video timeline / whole-recipe hypothesis | TwelveLabs Pegasus 1.5 (Bedrock) | Off (Bedrock) |
| **W3** | The video itself: actions, ingredients going in | **Amazon Nova 2** native video (Bedrock Converse) | Off (Bedrock): the designed primary video witness |
| **W4** | Speech, Hindi / English / Hinglish code-mix | **Sarvam Saaras v3** `codemix`, per 30 s chunk | **On** |
| W5 | Speech with ingredient keyterms | Deepgram Nova-3 (SageMaker) | Off |
| W6 | Speech, custom vocabulary from the ingredient catalog | Amazon Transcribe | Off (was Free-plan blocked; now allowed on Paid, not re-enabled) |
| **W7** | Kitchen metrology: spoon/cup/bowl sizes and fill at the moments other witnesses found | `andaaz_metrology` (CPU, OpenCV) | **On** |
| W8 | Moment index (video embeddings) | TwelveLabs Marengo 3.0 | Off |
| W10 | Speech fallback | Open-source Whisper on a SageMaker serverless endpoint | Off by default; worked end to end on 19 Dec |
| W11 | Speech on our own GPU | `Oriserve/Whisper-Hindi2Hinglish-Prime` over HTTP | Off |

In the no-Bedrock demo the enabled set is `w0_captions, w4_saaras, w7_geometry, w10_whisper, w11_gpu_asr` (W10/W11 skip themselves when their endpoint is off).

### Building the recipe

- **Designed path:** Nova 2 Lite / Pro (Bedrock) reads the fused evidence and writes ingredients, amounts and real steps; a decision layer (*Jev*, J1–J7 in `PLAN.md`) routes between models.
- **Demo path (no Bedrock):** an **offline rule-based builder**. It matches transcript words to the ingredient catalog (with fuzzy synonyms across Indian languages), reads amounts from speech ("two tablespoons", "dedh chammach"), uses priors when no amount was said, and groups ingredients into steps by time.

### Mom's follow-up questions

- At most 3 per recipe, highest priority first (mom-ux rule). Each carries the moment in the video it is about (`t`); the app shows that frame from mom's own copy of the video, and tapping it plays the ±4 s around it.
- Answers are read by `clarify.apply_answers`. Offline it understands **amounts** ("dedh chammach, zyada nahi") and **"don't know"** phrases ("pata nahi"). With Bedrock, Nova 2 Lite reads anything the rules can't.

---

## 3. Voice

| Use | How | State |
|---|---|---|
| Steps and mom's questions read aloud | Server renders each line with **Amazon Polly Kajal** once (`GET /recipes/{id}/voice`); the app plays the mp3 and falls back to on-device TextToSpeech when a clip is missing | Live |
| Live cooking companion (two-way talk while cooking) | WebSocket `/live/voice`; engine Nova 2 Sonic → Gemini Live → on-device, chosen by a chip in live mode | Nova 2 Sonic is not offered in Sydney; Gemini needs a key; on-device works |
| Mom answering questions | Hold-to-talk, on-device speech recognition, text sent to the server | Live |

---

## 4. Learner side (phone)

| Feature | AI / vision | Where it runs |
|---|---|---|
| Live camera checks: fill line, doneness colour, framing | OpenCV on the CameraX analysis stream, compared with the recipe's targets (Lab colour, ml) | On the phone |
| Bowl measurement (production path) | ARCore poses + OpenCV silhouettes across views; fits a round bowl and computes capacity | On the phone, no cloud |
| Bowl measurement (prototype) | **SAM 2.1 tiny** outlines on 12+ views, profile fit by chamfer distance (`tools/bowl_ai.py`) | Laptop worker over `adb reverse`; not on AWS |

No learner camera frames, poses or images are sent to AWS or any AI model (see `AGENTS.md`, "AWS and media boundary").

Bowl 1 result (laptop prototype): the outlines were right (depth 4.11 cm against 4.1 cm true) but the scan stopped after ~11 cm of sliding, which made the size 1.18× too big (538 ml against ~250 ml). A 20 cm slide gate was added; the rescan is still to do.

---

## 5. What we measured on 20 Dec (real AWS, real video)

Test: a YouTube "plain paratha" video, uploaded from the phone through the signed-in app, processed on the t3.micro server.

| Stage | Result |
|---|---|
| Upload, sign-in token, S3 copy | Worked |
| Processing time | ~4 min for a 4-minute 360p video (stabilise is the slow part); ~8 min for a 26 MB video |
| Memory | Peak ~700 MB of 909 MB with swap; no out-of-memory |
| **Speech (Sarvam)** | **Near word-perfect** against the reference transcript, and cleaner than YouTube's captions ("rest" not "test", "rolling the parathas" not "drooling the parrot", "ajwain" not "H vine") |
| **Recipe (offline builder)** | **Poor**: see below |

What the offline builder got wrong, with a correct transcript in hand:

- **False ingredients from ordinary words:** "bell" (from "bell icon") → *Jaggery* (Kannada *bella*); "plain" → *Breadcrumbs (plain / panko)*; "parathas", "thicker than", "try" became ingredients; curd (a serving suggestion) became an ingredient.
- **Unit conversion:** "one cup of wheat flour" → 480 ml (should be ~240 ml); "two tablespoons of oil" → 90 ml (should be ~30 ml).
- **Steps:** four "Add X, Y, Z" steps; no kneading, resting, rolling, folding, cooking or flipping.
- **Optional ingredients:** "you could also add jeera or ajwain" became two required ingredients.
- **Answers:** mom saying ajwain was "optional" was skipped; the reader has no rule for "optional" or "not used".
- **Dish name hint wins:** typing "aloo paratha" for a plain paratha made it a "Punjabi stuffed aloo paratha".

An earlier upload whose file carried a Spanish dubbed audio track was transcribed (correctly) as Spanish, and the builder turned Spanish words into ingredients ("cucharadas", "masa" → fish). Input audio language matters.

Offline eval harness (`uv run python -m andaaz_eval`, 5 fixtures): with all witnesses, 5/5 dishes, ingredient recall 1.00, amounts 0.96; recall drops to 0.39 without speech. Voice eval on real AWS (Polly reads fixtures, Whisper hears them): 0.54 recall against 0.95 for exact text.

---

## 6. Bedrock status

- Free plan: every Bedrock call returned `Operation not allowed`; Transcribe was blocked by the plan's SCP.
- **Upgraded to the Paid plan on 20 Dec** with a $100 monthly spend limit. Transcribe now works.
- Bedrock still returns `Operation not allowed` (API and console playground). Cause: the account's applied quotas for Nova are **0** (default is 2,000 requests and 8M tokens per minute).
- Quota increases for Global Nova 2 Lite (requests and tokens per minute) were requested on 20 Dec and are **pending** AWS review.

When Bedrock opens: turn off `ANDAAZ_API_NO_BEDROCK`, grant the server role `bedrock:InvokeModel` for the Nova profiles, and W3 (video), the Nova recipe builder and Nova answer reading come back.

---

## 7. Next steps for AI quality

In order of payoff for the demo:

1. **Rule fixes in the offline builder** (no model needed): don't fuzzy-match common English words (bell, plain, try); skip intros such as "subscribe… bell icon"; fix cup and tablespoon conversions; treat "you could also add" as optional; don't use the typed dish name over what was said.
2. **Answer reader rules:** "optional / chahe to" → mark optional; "not used / nahi dala / galat" → remove the ingredient and close the question.
3. **An LLM fallback until Bedrock opens:** Sarvam's chat model (same key as speech, strong in Hindi) for writing steps and reading answers; switch to Nova 2 Lite when the quota is granted.
4. **Server `stage` in `/recipes`** (`preparing`, `listening`, `writing`, `voicing`) so the app's progress bar shows real progress instead of a time estimate.
5. **Bowl:** rescan Bowl 1 with a 25 cm slide, then Bowl 2.

---

## 8. Privacy and cost notes

- Mom's video and audio go to: our S3 bucket, our EC2 server, and **Sarvam's API** (speech). Nothing else today. Polly receives only recipe text.
- The learner's camera never leaves the phone.
- Uploaded videos are also kept on mom's phone so questions and clips play locally (shortcut: never pruned).
- Cost so far is well inside the credits; the $100 monthly spend limit pauses the project if reached. Delete the stack and the helper roles (`AndaazCloudFormationDeploy`, `AndaazOps`, `AndaazSageMakerExecutionRole`) after the hackathon.

## 9. Sharing and privacy (21 Dec 2026, branch `claude/share-links-plan`, live on the server)

- Recipes become private to the person who made them; others see one only after opening its share link and signing in ([share-links.md](share-links.md)).
- The public `/r/<token>` page shows the written recipe only: no owner details, no video, no Mom's clips.
- No AI changes: Nova finalize, Polly and the speech pipeline work the same for shared recipes; people it's shared with can't answer Mom's questions or re-run finalize.
- Two sample recipes (Black tea, Authentic German Potato Salad) are visible to every account so a new sign-up isn't empty; they're read-only to everyone but Parth.
