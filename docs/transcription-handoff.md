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
