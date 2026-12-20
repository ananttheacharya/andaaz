# Transcription work: handoff (2026-12-19)

Goal: Hindi + English transcription of cooking videos that works on real AWS, with reels and YouTube
shorts (whose captions or descriptions contain the recipe) used as labelled data.

## What already exists
- ASR witnesses in `services/capture/src/andaaz_capture/witnesses/`: W4 Sarvam Saaras, W5 Deepgram
  Nova-3 (ingredient keyterms), W6 Amazon Transcribe (`hi-IN` + `en-IN` multi-language ID), W0 captions.
- `services/capture/src/andaaz_capture/asr_fusion.py` merges them word by word (ROVER) with hand-set
  per-language weights (`DEFAULT_WITNESS_PRIORS`).
- No real model has been called yet; everything runs on mocks. `eval/src/andaaz_eval/` is empty.
- The Android app speaks and listens with on-device `TextToSpeech` / `SpeechRecognizer` (`android/.../voice/`).

## Decisions
- A reel's description is a recipe, not a transcript, so it can't supervise ASR word by word. Use it for
  vocabulary, recipe-level scoring (ingredients and amounts heard) and learning fusion weights.
- No fine-tuning before the deadline (Dec 20, ~10 PM IST). Whisper fine-tuning on SageMaker is a stretch goal.
- Transcribe is the must-work service, with a custom vocabulary built from `db/seeds/ingredients.yaml`.
  Add Saaras only if the Marketplace subscription and GPU quota come through. Skip Deepgram for the hackathon.
- Voice-over: Amazon Polly, neural voice Kajal (speaks Hindi and English). Keep on-device listening for
  the learner's voice commands.
- Media is never committed. Clips go to `s3://<ANDAAZ_MEDIA_BUCKET>/eval/clips/`, each with a `.txt` of
  its caption or recipe text. Only clips the team has the right to use; no scraping YouTube or Instagram
  (both are also blocked by the cloud session's network).

## AWS access
- A limited IAM user (Transcribe, Polly, Bedrock invoke, one S3 bucket; no SageMaker) whose key is set as
  environment variables on the cloud environment: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
  `AWS_REGION=us-east-1`, `ANDAAZ_STORAGE_BACKEND=s3`, `ANDAAZ_MEDIA_BUCKET`, `ANDAAZ_BUCKET_OWNER`.
- Check first: `uv run python -c "import boto3; print(boto3.client('sts').get_caller_identity()['Arn'])"`.

**The account is Parth's AWS project <account-id>, locked to Sydney (`ap-southeast-2`), Free plan.**
Every other region is denied, so the `us-east-1` values above are out of date (it was the region lock,
not an SCP aimed at Polly). On the Free plan, Transcribe and Bedrock are unavailable until Parth upgrades
the project to the Paid plan. Nobody can edit the project's SCPs, and nobody should widen IAM to work
around a denial.

Checked from this cloud session in `ap-southeast-2` with the `MadhavClaude` key (2026-12-19, evening):
| Call | Result |
|---|---|
| `sts:GetCallerIdentity` | works |
| `polly:SynthesizeSpeech`, Kajal neural, `hi-IN` | **works** |
| `s3:CreateBucket` `andaaz-media-<account-id>-ap-southeast-2` | denied: no identity-based policy allows it; bucket not created |
| `transcribe:ListTranscriptionJobs` / `ListVocabularies` | denied: no identity-based policy allows it |
| `bedrock:InvokeModel` `global.amazon.nova-2-lite-v1:0` | denied: no identity-based policy allows it |

So for this key, Polly is the only real AWS service. S3, Transcribe and Bedrock are blocked first by
`MadhavClaude`'s own IAM policy (only the project owner can change that), and Transcribe and Bedrock
would then still need the Paid plan.

**Rechecked later the same evening, after Parth added the IAM policy:** S3 works (bucket
`andaaz-media-<account-id>-ap-southeast-2` created; put, get and delete ok) and Polly works. Transcribe is
now an explicit deny from SCP `p-azo520hl`, and Bedrock (`global.amazon.nova-2-lite-v1:0`,
`apac.amazon.nova-pro-v1:0`, `amazon.titan-embed-text-v2:0`) returns `ValidationException: Operation not
allowed`. Both are the Free plan: only the Paid-plan upgrade unblocks them.

## What got built without AWS (2026-12-19)
- **Eval harness**, `eval/src/andaaz_eval/`: `uv run python -m andaaz_eval` rebuilds the 5 offline
  fixtures in mock mode with every witness, each witness alone, and each one left out, then scores them
  against `eval/labels/fixture_*.recipe.yaml` (dish, ingredient recall and precision, amounts in range,
  questions to mom on ambiguous units, WER when a label has `reference_transcript`). With all witnesses,
  5/5 dishes are right, recall is 1.00, and amounts are 0.96 (chai sugar 12.5 g vs 4-12 g; it is still
  asked to mom). Speech carries most of it: recall drops to 0.39 without W6. The fixtures are authored, so
  these numbers check the pipeline's logic, not real-world accuracy. Three fixture labels were stale
  (the catalog now has poha, rava_coarse, olive_oil, kanda_poha, rava_upma, pasta_aglio_e_olio) and were
  updated; "chavinusar" means "to taste" and is now part of salt, not its own ingredient.
- **Transcribe custom vocabularies**, `andaaz_capture.transcribe_vocab`: about 1,900 en-IN phrases
  (English plus romanized Hindi: jeera, chammach, katori) and about 500 hi-IN phrases (Devanagari) from
  `db/seeds/ingredients.yaml` and `units.yaml`. `--create` makes them in AWS, and
  `ANDAAZ_TRANSCRIBE_VOCABULARY=andaaz-cooking` makes W6 use them (per language in multi-language jobs).
  Untested against real Transcribe.
- **Polly Kajal voice for recipe lines, working on real AWS** (Sydney, this key): `GET /recipes/{id}/voice`
  (`?servings=` like the recipe route) returns every step line and every open question to mom with an
  `audio_url` (`/assets/{id}/voice/<hash>.mp3`). Lines are cleaned for speech ("1½" -> "1 and a half",
  "(~13 ml)" dropped) and cached by text, so each line is paid for once. Off unless
  `ANDAAZ_ENABLE_POLLY=1` (`ANDAAZ_POLLY_REGION`, default ap-southeast-2); when off or when Polly fails,
  `audio_url` is null and the app speaks that line on-device. On the chai fixture: 7 lines in about 5 s,
  then 0.01 s from the cache. Romanized Hinglish questions are read by Kajal's en-IN side; Devanagari
  text goes to hi-IN.

## Without the Paid plan: other AWS services (2026-12-19 night)

The team can't use the Paid plan, so Transcribe and Bedrock stay blocked. `uv run python tools/aws_probe.py`
makes one tiny call per service and labels each block: **PLAN** (AWS-owned, unfixable), **IAM** (Parth can
add it) or **ALLOWED** (the call got past both and only failed on our dummy input).

| Service (ap-southeast-2) | Result with `MadhavClaude` |
|---|---|
| S3, Polly | work |
| Transcribe, Bedrock | PLAN |
| SageMaker CreateModel / CreateEndpointConfig / CreateEndpoint | ALLOWED |
| SageMaker InvokeEndpoint / DescribeEndpoint, CloudWatch Logs | IAM |
| Rekognition, Textract, Translate, Comprehend, Lex, Lambda, DynamoDB | IAM (plan unknown until IAM is added) |

**New speech path: W10, Whisper on SageMaker.** `w10_whisper` sends each <= 30 s FLAC chunk to an
open-source Whisper model (`openai/whisper-small`) in AWS's Hugging Face inference container on a
**serverless** endpoint (6 GB, pay per second of use, nothing running when idle). It is a normal speech
witness: ROVER fusion weights it at 0.9 for Hindi/Hinglish and 1.0 for English. Opt in with
`ANDAAZ_ENABLE_WHISPER=1` (endpoint name `ANDAAZ_SM_WHISPER_ENDPOINT`, default `andaaz-whisper`).

    python -m andaaz_capture.whisper_endpoint deploy --role-arn arn:aws:iam::<account-id>:role/AndaazSageMakerRole
    python -m andaaz_capture.whisper_endpoint test clip.flac
    python -m andaaz_capture.whisper_endpoint delete

Not yet run on AWS: it needs Parth to (1) create the execution role `AndaazSageMakerRole` and (2) give
`MadhavClaude` invoke/describe/delete and `iam:PassRole` on that role. Whether the plan allows the
endpoint to actually start is only known once it's deployed. Untested guesses: the container tag
(`huggingface-pytorch-inference:2.1.0-transformers4.37.0-cpu-py310-ubuntu22.04`, override with `--image`)
and whisper-small's speed on a serverless CPU.

**Run on AWS, 2026-12-19 night (after Parth added the role `AndaazSageMakerExecutionRole` and the
permissions):** the plan let the serverless endpoint start. The account's serverless memory quota is
**3072 MB** (6144 was refused), and whisper-small fits. A 19 s clip took 44 s cold and 12 s warm; the
endpoint was ready about 2.5 minutes after create. Whisper turns Hinglish into **English** ("adrak" →
"ginger", "chai patti" → "tea powder") but keeps every amount. End to end, a 50 s Polly Kajal Hinglish
voice-over of masala chai over a test video (W10 + W7, offline builder, no Bedrock) gave all 6
ingredients with the right amounts in 35 s. Fixed on the way: "turn" was fuzzy-matched to toor dal (now
everyday English words never fuzzy-match), "tea powder" is now a tea_leaves synonym, and AWS clients fall
back to env keys when the `bharat-builds` profile doesn't exist. The endpoint was **deleted** after the
test, as Parth asked: redeploy with `--role-arn arn:aws:iam::<account-id>:role/AndaazSageMakerExecutionRole`.

Probe after Parth's changes: **Rekognition DetectLabels/DetectText work** (it read "HALDI 1 TSP" off a test
image); Translate and Comprehend are PLAN-blocked.

Recipe building without Bedrock: the orchestrator's offline (rule-based) builder already works; the eval
shows speech alone finds 94% of ingredients on the fixtures. Vision (W3 Nova) has no replacement yet;
Rekognition DetectLabels on keyframes is the candidate if IAM is added and the plan allows it.

## Speech accuracy on AWS and the demo path (2026-12-20 early)

`ANDAAZ_MEDIA_BUCKET=andaaz-media-<account-id>-ap-southeast-2 uv run python -m andaaz_eval.voice_eval`
(endpoint up first). Polly Kajal reads each fixture's script, W10 hears it on SageMaker, the rule-based
builder makes the recipe. The Indic scripts are hand-written in Devanagari (`eval/fixtures/devanagari/`)
so Kajal's Hindi voice reads natural Hindi/Marathi. Clean studio speech, so treat these as upper bounds.

| 5 fixtures | dish | ingredient recall | precision | essential recall | amounts in range |
|---|---|---|---|---|---|
| perfect transcript (no ASR) | 1.00 | 0.95 | 1.00 | 1.00 | 0.96 |
| W10 auto (Whisper picks; Hinglish comes out in English) | 1.00 | **0.54** | 0.74 | 0.60 | 0.74 |
| W10 `capture` (forced Hindi/Marathi, Devanagari, word times) | 1.00 | 0.30 | 0.72 | 0.29 | 0.78 |
| W10 auto, Kajal's English voice reading romanized Hinglish | 1.00 | 0.44 | 0.76 | 0.46 | 0.67 |

- **Speech recognition is the bottleneck**: the builder finds 95% of ingredients from exact words, about
  half through whisper-small. Auto mode is the better default; it sometimes squashes a long Hindi passage
  into a few English words (gajar halwa: "2 tbsp. Ghee. Add 1 tbsp. Cumin seeds..."). Forced Hindi keeps
  mom's own words and word times but whisper-small's Hindi spelling is poor ("गी" for घी, "दूड" for दूध).
- Tried and dropped: `vasista22/whisper-hindi-small` (Hindi fine-tune) took ~135 s per 29 s chunk on
  serverless CPU, past the 60 s invoke limit. Bigger Whisper models don't fit the account's 3 GB
  serverless quota; a GPU instance endpoint would, but that is the Paid plan's credit.
- Builder fixes found by the eval: 2-letter Devanagari words count (घी), टेबलस्पून/टीस्पून and Marathi
  दोन/पाच are amounts, everyday English words never fuzzy-match ("turn" was toor dal).
- **Fusion weights were not learned** (Plan A step 6): only one speech witness runs on this account, so
  there is nothing to weigh against. The hand-set priors stay.

**Demo path, all on AWS without Bedrock** (checked end to end):

    uv run python -m andaaz_capture.whisper_endpoint deploy --role-arn arn:aws:iam::<account-id>:role/AndaazSageMakerExecutionRole
    ANDAAZ_API_MOCK=0 ANDAAZ_API_NO_BEDROCK=1 ANDAAZ_ENABLE_WHISPER=1 ANDAAZ_ENABLE_POLLY=1 \
      AWS_REGION=ap-southeast-2 ANDAAZ_STORAGE_BACKEND=local uv run uvicorn tools.api:app --port 8000
    # ...demo...
    uv run python -m andaaz_capture.whisper_endpoint delete

Upload a video → W10 Whisper (SageMaker) + W7 geometry → rule-based recipe → `GET /recipes/{id}/voice`
gives Kajal audio for every step and question. A narrated chai video gave all 6 ingredients right and 9
voice lines with audio. The first call after deploy is a ~45 s cold start: warm it with
`whisper_endpoint test clip.flac` before demoing.

## Plan A (next steps, in order)
1. Verify AWS access; create the media bucket in us-east-1 if missing.
2. Build a Transcribe custom vocabulary (`hi-IN`, `en-IN`) from the ingredient catalog synonyms and wire
   it into `w6_transcribe.py`.
3. Run Transcribe on one Hindi clip end to end (`spikes/s5_transcribe.py` is a starting point).
4. Dataset builder: clips + caption/description text -> `eval/labels/*.recipe.yaml` + a cooking lexicon.
5. Evaluation in `eval/src/andaaz_eval/`: per-witness and fused ingredient/amount recall, plus WER where
   human captions exist.
6. Learn the fusion weights per language from that data instead of the hand-set priors.
7. Polly Kajal voice-over for live-mode step lines.

Ownership: this code is in `services/` (recipe side in `AGENTS.md`); log changes there.
