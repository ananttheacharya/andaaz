# Andaaz

> *"Namak? Bas andaaz se."* Mom never measures. Andaaz learns her recipes anyway.

**Andaaz** turns a shaky, phone-recorded video of mom or grandma cooking and talking in Hinglish, Kannada, Marathi, Tamil, Telugu or English into a **verified Recipe Graph**. That graph holds every ingredient, a measured quantity for each one, the techniques, the steps and the doneness cues.

You can then cook from it in two ways:
- **Classic mode:** the ingredients, quantities and steps.
- **Live mode:** the phone camera measures *your* bowls, watches what you're doing, compares it with mom's own reference moments, and speaks up when something is off, e.g. "that's more sugar than mom used", "grate it finer", "keep reducing, it isn't there yet".

Built for **Bharat Builds: Winter Hacks** (WeMakeDevs × AWS, Dec 17–20 2026), for everyone cooking mom's winter food away from home: gajar ka halwa, ellu-bella, til-gul, sarson ka saag, plum cake.

## How it works (one screen)

```
 Mom's video ──► S3 ──► Step Functions "Deep Capture"
                        ├─ W1/W2  TwelveLabs Pegasus 1.5 (Bedrock)   timestamped segments + recipe hypothesis
                        ├─ W3     Amazon Nova 2 Lite (Bedrock)       independent video witness
                        ├─ W4–W6  Sarvam Saaras · Deepgram Nova-3 (SageMaker/Marketplace) · Amazon Transcribe
                        ├─ W7     SageMaker: SAM 3 + Depth Anything 3 → bowl sizes, fill volumes (ml)
                        ├─ W8     TwelveLabs Marengo 3.0 (Bedrock)   moment search index
                        └─► Orchestrator agent (Strands + GPT-6.3 Astra on Bedrock, AgentCore Runtime)
                              → Verifier agent → ≤5 questions for mom → Recipe Graph (S3 + Aurora)

 Learner's phone ── ARCore + MediaPipe + YAMNet (on-device) ──WSS──► AgentCore "live-companion"
                    bowl metrology · events · reference compare (Nova 2 Lite) · reasoning (Astra) · Transcribe ⇄ Polly
```

Full details are in [`docs/PLAN.md`](docs/PLAN.md). Start with [`docs/team-workstreams.md`](docs/team-workstreams.md).

## Repo map

| Path | What |
|---|---|
| `docs/` | Plan, architecture, model selection, capture engine, perception spec, data model, API contract, eval, AWS setup, team workstreams |
| `schemas/` | **Contracts.** JSON Schemas for the Recipe Graph, Kitchen State and the live WebSocket protocol, plus examples |
| `db/` | Aurora PostgreSQL migrations and seed catalogs (andaaz units, ingredients, utensils, techniques, dishes) |
| `services/common` | Config, Bedrock router with a cost ledger, andaaz quantity ontology |
| `services/capture` | Deep Capture pipeline: preprocess and witnesses W1–W9 |
| `services/agents/capture_orchestrator` | Orchestrator, verifier and clarify agents (Strands on AgentCore Runtime) |
| `services/agents/live_companion` | Live-mode WebSocket runtime: state machine, evaluators, intervention policy |
| `services/ml/metrology` | Shared geometry: rim-ellipse fit, plane-anchored sizing, volume models, colour/ΔE2000 |
| `services/ml/geometry_container` | SageMaker inference container (SAM 3 + Depth Anything 3 + YAMNet) |
| `spikes/` | **Day-0 go/no-go scripts**: Pegasus, Nova video, Astra, Marengo, Transcribe, Strands, AgentCore WS |
| `infra/` | AWS CDK app (Cognito, S3, Aurora, API, Step Functions, Budgets) |
| `android/` | Perception SDK + debug app (product UI comes later) |
| `eval/` | Ground-truth labels, scorers, ablation runner |
| `tools/cli.py` | `validate`, `ingest`, `replay`, `eval`, `endpoints up/down` |

## Quickstart

Prerequisites: Python is handled by `uv`; you also need ffmpeg, the AWS CLI and Node 20+ (for CDK).

```bash
make setup        # uv sync --all-packages (Python 3.12)
make test         # metrology + quantities + schema tests
make validate     # schemas, example graph, seed catalogs
cp .env.example .env   # fill in after AWS setup (docs/aws-setup.md)
```

## Hackathon hygiene

- **Commit early and often.** Repo history must match the event dates.
- **Never commit media or secrets.** Videos go to S3; keys go to Secrets Manager or `.env`.
- **AWS must be visible in the demo video**: Bedrock, AgentCore, Step Functions, SageMaker, Transcribe, Cognito, Aurora.
- **List AI coding tools in the writeup.** This repo was scaffolded with Claude Code.
- **Make the repo public before submitting.** Submit by about 10 PM IST on Dec 20, ahead of the midnight form close.
