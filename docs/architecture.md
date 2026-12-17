# Architecture

```
                         ┌──────────────────────── Android app (Cognito auth) ────────────────────────┐
                         │  Perception SDK (on-device, free): ARCore planes + raw depth + pose ·       │
                         │  MediaPipe Hands + Object Detector · YAMNet · tracker · gates · events ·    │
                         │  recorder                                                                   │
                         └───────┬───────────────────────────────────────────────┬────────────────────┘
                     REST (JWT)  │                                    WSS (JWT)  │
                                 ▼                                               ▼
      API Gateway (Cognito authorizer) → Lambda                 AgentCore Runtime "live-companion"
      recipes · captures · uploads(presign) ·                   fusion · metrology · state machine ·
      questions · families · utensils · import                  evaluators · policy · Transcribe ⇄ Polly ·
                                 │                               Strands agent (Astra) · Nova 2 Lite checks
                                 ▼                                 │  Gateway (MCP tools) · Memory
   S3 raw/ ──EventBridge──► Step Functions "deep-capture"          ▼
        ├─ preprocess (Lambda container + ffmpeg)            Aurora PG Serverless v2 (Data API, pgvector)
        ├─ Parallel witnesses → S3 captures/<id>/witness/*.json      ▲
        │    W1/W2 Pegasus 1.5 · W3 Nova 2 Lite · W4 Saaras · W5 Deepgram · W6 Transcribe
        │    W7 SageMaker geometry (SAM 3 + DA3 + YAMNet) · W8 Marengo 3.0 · W9 BDA
        ├─ AgentCore "capture-orchestrator" (Strands + Astra) ─────────┘
        ├─ AgentCore "verifier"
        └─ persist → Recipe Graph JSON/YAML (S3, versioned) + rows (Aurora) → status needs_answers
                                         mom answers → clarify → verified_by_author
Observability: AgentCore Observability + CloudWatch; per-call token/$ ledger (llm_calls table); AWS Budgets
```

## Flows

### 1. Capture (mom)
1. The app requests `POST /captures`, which returns presigned multipart upload URLs.
2. The app uploads one or more clips to `s3://media/raw/<capture_id>/`.
3. `POST /captures/{id}/start` triggers the Step Functions execution.
4. Witnesses run in parallel. Each is cached by content hash, so a re-run is free.
5. The orchestrator builds the graph. The verifier then tries to falsify it.
6. The graph is persisted and the status becomes `needs_answers`.
7. The app shows up to 5 questions, each with a frame and a clip. Mom answers by voice.
8. `POST /recipes/{id}/answers` triggers the clarify agent, which patches the graph to a new version with status `verified_by_author`.

### 2. Classic mode (learner)
`GET /recipes/{id}?servings=2` returns the graph with quantities scaled. Each quantity is also converted into the learner's own calibrated utensils, e.g. "¾ of your blue katori".

### 3. Live mode (learner)
1. The app opens `wss://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/<arn>/ws` with `Authorization: Bearer <jwt>` and sends `session.start`.
2. The runtime loads the graph and compiles the per-step `checks`, then pre-synthesises the step lines with Polly.
3. The phone streams `kitchen_state` deltas (2–5 Hz), events, keyframes and depth ROIs on demand, plus PCM audio.
4. Deterministic evaluators handle most checks. Nova 2 Lite runs on events, comparing the learner's clip with mom's reference frame. Astra handles diagnosis and Q&A.
5. The policy decides what gets spoken. The response carries `intervention{text, audio, ref image, mom clip, overlay}`.
6. Every event and intervention is checkpointed to Aurora. The client reconnects every 60 minutes or less, reusing the same session ID.

## Region and latency
- Everything runs in **us-east-1**: model availability, the Pegasus bucket rule, and GPU stock. See [model-selection.md](model-selection.md).
- From India, live mode adds about 250 ms of round-trip time. Budget:
  - **Deterministic alert:** about 0.5 s end to end.
  - **Nova check:** about 2 s.
  - **Astra answer:** about 5–10 s, only for non-urgent explanations.

## Why these boundaries
- **Witnesses are independent and cacheable.** Ablations become simple and re-running the orchestrator is cheap.
- **All geometry lives in one Python library** (`services/ml/metrology`). Capture and live share it, and it's unit-tested on synthetic scenes.
- **The schemas in `schemas/` are the contract** between Python, Kotlin and the LLM prompts.
