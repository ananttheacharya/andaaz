# Team workstreams and Day-0 checklist

**Deadline: the form closes Dec 20 at midnight IST. Our internal target is to submit by about 10 PM.**

## Owners

| | Workstream | Owns | Primary dirs |
|---|---|---|---|
| **A** | Capture engine | Preprocess, witnesses W1–W9, orchestrator, verifier, clarify loop | `services/capture`, `services/agents/capture_orchestrator` |
| **B** | Perception | Android perception SDK, metrology library, the "teach me your bowls" calibration, recorder | `android/`, `services/ml/metrology`, `services/ml/geometry_container` |
| **C** | Live runtime | WebSocket runtime, state machine, evaluators, policy, speech, replay | `services/agents/live_companion` |
| **D** | Platform, data, eval, demo | AWS account and quotas, CDK, Aurora schema and seeds, REST API, eval scorers, recordings, demo video, writeup | `infra/`, `db/`, `eval/`, `docs/` |

With 3 people, A also takes D's infra, and C takes the REST API.

## Priorities (never start P1 while your P0 is red)

- **P0, must be in the demo:**
  - Preprocess, plus W1 and W2 (Pegasus) and W6 (Transcribe).
  - Orchestrator, then the mom-question loop, producing a valid Recipe Graph.
  - Live step tracking.
  - Bowl metrology with the "show me" portion check.
  - Doneness check.
  - Hinglish voice.
- **P1:**
  - W3 (Nova), W4 (Saaras), W5 (Deepgram), W7 (geometry), W8 (Marengo).
  - Verifier and self-consistency.
  - BDA, cut-size check, YAMNet whistle and sizzle, YouTube import, AgentCore Memory.
- **P2:**
  - Custom Indian-kitchen detector (trained on SageMaker, exported to TFLite).
  - Nova 2 Sonic voice.
  - pgvector search.
  - Web-recipe import.

## Day 0: Dec 17 (today). Long-lead items first

### D: account, access, quotas (start now; approvals can take hours)
- [ ] Create the AWS account and an IAM user with profile `bharat-builds`. Region: **us-east-1**. See [aws-setup.md](aws-setup.md).
- [ ] Set AWS Budgets alerts at $50, $150 and $250. Submit the WeMakeDevs credits request form.
- [ ] Bedrock model access: Pegasus 1.5, Marengo Embed 3.0, Nova 2 Lite, GPT-6.3 Astra, Titan Text Embeddings V2.
- [ ] AWS Marketplace subscriptions: **Sarvam Speech To Text (Saaras v3)** and **Deepgram Nova-3 Multilingual STT**.
- [ ] Service Quotas → SageMaker → endpoint usage for `ml.g6e.xlarge`, `ml.g6.2xlarge` and `ml.g6.xlarge`, at least 1 each.
- [ ] Check Billing → Credits to see whether Marketplace-billed models (Pegasus, Sarvam, Deepgram, Astra?) are covered.
- [ ] `cd infra && cdk bootstrap && cdk deploy AndaazData`, which creates S3, Cognito and Aurora.
- [ ] Apply `db/migrations/0001_init.sql`.

### Everyone: go/no-go spikes (`spikes/`, results in `spikes/RESULTS.md`)
- [ ] **s1** Pegasus 1.5 segments on a 3-minute shaky chai clip. Check segment quality, **whether it hears speech**, and latency.
- [ ] **s2** Nova 2 Lite on a 30–60 s clip, with JSON via a forced tool.
- [ ] **s3** Astra with 40 frames and a native JSON schema; record p50 latency.
- [ ] **s4** Marengo 3.0: async video embeddings, then a text query, then top-k moments.
- [ ] **s5** Transcribe on 2 hand-transcribed 2-minute clips (hi-IN and kn-IN). Compute WER/CER.
- [ ] **s6** AgentCore Runtime WebSocket echo with a Cognito JWT; record the round-trip time.
- [ ] **s7** Strands Agent + Astra tool calling.
- [ ] **B:** ARCore Raw Depth on each team phone. Check the device support list.
- [ ] **s9** Languages: Polly voices and streaming Transcribe for hi/kn/mr/ta/te. Also check whether ARCore can run while the phone records video (mom's "show the katori").

### Freeze contracts (end of Day 0)
- [ ] `schemas/recipe_graph.schema.json` v1.0
- [ ] `schemas/kitchen_state.schema.json` v1.0
- [ ] `schemas/live_protocol.schema.json` v1.0
- [ ] After the freeze, breaking changes need a PR that touches the backend and Android together.

### Data: the critical path. Ask families TODAY
- [ ] Mom or grandma records **masala chai**, about 5 minutes. Use a phone propped up or handheld, and have her talk naturally.
- [ ] Mom or grandma records the **hero dish** (gajar ka halwa, or a Sankranti dish). Get one in Hindi and one in Kannada. She can pause the recording during long simmers.
- [ ] Metrology ground truth: measure our katoris and bowls with water (fill to 50, 100 and 150 ml) and a ruler. Record the scans.
- [ ] Scripted-mistake "attempt" videos: extra sugar or salt held up to the camera, coarse grating, high flame or browning, taking it off the heat early, a skipped step. Label them in `eval/labels/`.
- [ ] Upload the videos to `s3://<media-bucket>/raw/` and **never to git**.

## Dec 18
- **A:** P0 capture end to end on chai, then on the hero dish.
- **B:** perception SDK (ARCore, MediaPipe, gates, events, recorder, WebSocket client). Metrology v1 against the water ground truth.
- **C:** live runtime protocol, state machine, policy, Transcribe in and Polly out, replay tool.
- **D:** REST Lambdas, seed loader, eval scorers.

## Dec 19
- **A:** P1 witnesses, verifier, clarify loop.
- **B:** calibration flow, AR overlay hints, YAMNet.
- **C:** portion, doneness and order evaluators; Nova and Astra judgments; Memory.
- **All:** full kitchen run and ablation eval #1. Product UI integration starts.
- **Evening:** record demo footage.

## Dec 20
- Fix eval gaps, then write `eval/report.md` (the ablation table goes into the writeup).
- Demo video, 3 minutes or less, uploaded to YouTube as unlisted by about 8 PM. Check it in a signed-out browser.
- Writeup: problem, build, where AWS fits, and the AI tools used.
- Make the repo public, then **submit by about 10 PM**.

## Conventions
- **Branches:** `a/…`, `b/…`, `c/…`, `d/…`. Keep PRs small and merge to `main` often; CI runs `pytest` and schema validation.
- **Bedrock calls:** every call goes through `andaaz_common.bedrock`. That writes to the cost ledger and enforces the 200K-input guard.
- **Witness outputs:** written to `s3://<bucket>/captures/<capture_id>/witness/<name>.json` with the envelope in [capture-engine.md](capture-engine.md#witness-output-envelope).
- **Secrets:** Secrets Manager in AWS, `.env` locally. Never commit either.
