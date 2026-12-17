# Andaaz

> *"Namak? Bas andaaz se."* Mom never measures. Andaaz learns her recipes anyway.

**Andaaz** turns a shaky, phone-recorded video of mom or grandma cooking and talking in Hinglish, Kannada, Marathi, Tamil, Telugu or English into a **verified Recipe Graph**. That graph holds every ingredient, a measured quantity for each one, the techniques, the steps and the doneness cues.

You can then cook from it in two ways:
- **Classic mode:** the ingredients, quantities and steps.
- **Live mode:** the phone camera measures *your* bowls, watches what you're doing, compares it with mom's own reference moments, and speaks up when something is off, e.g. "that's more sugar than mom used", "grate it finer", "keep reducing, it isn't there yet".

Built for **Bharat Builds: Winter Hacks** (WeMakeDevs × AWS, Dec 17–20 2026), for everyone cooking mom's winter food away from home: gajar ka halwa, ellu-bella, til-gul, sarson ka saag, plum cake.

> **This repo currently holds the plan and the tech stack.** Code lands workstream by workstream; see [docs/team-workstreams.md](docs/team-workstreams.md).

## How it works

```
 Mom's video ──► S3 ──► Step Functions "Deep Capture"
                        ├─ W1/W2  TwelveLabs Pegasus 1.5 (Bedrock)   timestamped segments + recipe hypothesis
                        ├─ W3     Amazon Nova 2 Lite (Bedrock)       independent video witness
                        ├─ W4–W6  Sarvam Saaras · Deepgram Nova-3 (SageMaker/Marketplace) · Amazon Transcribe
                        ├─ W7     SageMaker: SAM 3 + Depth Anything 3 → bowl sizes, fill volumes (ml)
                        ├─ W8     TwelveLabs Marengo 3.0 (Bedrock)   moment search index
                        └─► Orchestrator agent (Strands + GPT-6.3 Astra on Bedrock, AgentCore Runtime)
                              → Verifier agent → ≤3 questions for mom → Recipe Graph (S3 + Aurora)

 Learner's phone ── ARCore + MediaPipe + YAMNet (on-device) ──WSS──► AgentCore "live-companion"
                    bowl metrology · events · reference compare (Nova 2 Lite) · reasoning (Astra) · Transcribe ⇄ Polly
```

## Docs

| Doc | What's in it |
|---|---|
| [PLAN.md](docs/PLAN.md) | The full plan: scope, priorities, timeline, verification, risks |
| [tech-stack.md](docs/tech-stack.md) | Every model, AWS service, library and tool, on one page |
| [model-selection.md](docs/model-selection.md) | Why each video and speech model was chosen, with sources |
| [architecture.md](docs/architecture.md) | System diagram and the capture, classic and live flows |
| [capture-engine.md](docs/capture-engine.md) | Deep Capture passes, witnesses, orchestrator tools, verifier |
| [mom-ux.md](docs/mom-ux.md) | Mom's capture UX: heads-up tips, live voice questions, final dish photo, recipe card |
| [perception-spec.md](docs/perception-spec.md) | On-device perception, metrology algorithms, evaluators, policy |
| [data-model.md](docs/data-model.md) | Aurora schema overview (ERD) |
| [api-contract.md](docs/api-contract.md) | REST endpoints and the live WebSocket protocol |
| [eval.md](docs/eval.md) | Datasets, metrics, ablation plan |
| [aws-setup.md](docs/aws-setup.md) | Account, model access, Marketplace, quotas, budgets |
| [team-workstreams.md](docs/team-workstreams.md) | Owners, **Day-0 checklist**, day-by-day plan, conventions |

## Contracts (reference specs)

| Path | What |
|---|---|
| `schemas/` | JSON Schemas for the Recipe Graph, Kitchen State and the live protocol, plus an example chai graph |
| `db/migrations/0001_init.sql` | Draft Aurora PostgreSQL schema |
| `db/seeds/` | Starter catalogs: andaaz units, ingredients with hi/kn/mr/ta/te synonyms, utensils, techniques, festive dishes |

## Hackathon hygiene

- **Commit early and often.** Repo history must match the event dates.
- **Never commit media or secrets.** Videos go to S3; keys go to Secrets Manager.
- **AWS must be visible in the demo video.**
- **List AI coding tools in the writeup.** The plan was drafted with Claude Code.
- **Make the repo public before submitting.** Submit by about 10 PM IST on Dec 20, ahead of the midnight form close.
