# Tech stack

One page listing everything Andaaz is built with. The reasons behind the model choices are in [model-selection.md](model-selection.md).

## AI models (all on AWS)

| Job | Model | Service |
|---|---|---|
| Primary video understanding (timestamped segments, recipe hypothesis, "look closer" clips) | TwelveLabs **Pegasus 1.5** (`us.twelvelabs.pegasus-1-5-v1:0`) | Amazon Bedrock |
| Second video witness, and the live fast check | Amazon **Nova 2 Lite** (`us.amazon.nova-2-lite-v1:0`) | Amazon Bedrock |
| Video moment search and live step localisation | TwelveLabs **Marengo Embed 3.0** (`us.twelvelabs.marengo-embed-3-0-v1:0`) | Amazon Bedrock |
| Reasoning brain: orchestrator, verifier, frame inspection, live Q&A | OpenAI **GPT-6.3 Astra** (`us.openai.gpt-6.3-astra`) | Amazon Bedrock |
| Structural video pass (chapters, on-screen text, objects), P1 | **Bedrock Data Automation** | Amazon Bedrock |
| Speech-to-text #1 (Indic, code-mixed) | **Sarvam Saaras v3** | SageMaker AI via AWS Marketplace |
| Speech-to-text #2 (multilingual, ingredient keyterms) | **Deepgram Nova-3** Multilingual | SageMaker AI via AWS Marketplace |
| Speech-to-text #3, fallback, and live streaming | **Amazon Transcribe** (batch and streaming) | Managed |
| Measurement: bowl size, fill volume, piece size | **SAM 3** + **Depth Anything 3** | SageMaker AI (custom container) |
| Kitchen sounds (sizzle, boil, pressure-cooker whistle, chopping) | **YAMNet** | SageMaker container and on-device TFLite |
| Voice out (Hinglish) | **Amazon Polly**, Kajal neural voice (en-IN/hi-IN) | Managed |
| Classifier between models, and decision gates: tier routing, live event triage, the speak gate, voice intent | **Jev** (TypeSafe AI), typed `choice`/`score`/`noul` with calibrated confidence. Nova 2 Lite is the fallback classifier. | External API (not on Bedrock), called from Lambda/AgentCore. Key in Secrets Manager. |
| Recipe search embeddings, P2 | **Titan Text Embeddings V2** | Amazon Bedrock |
| Live speech-to-speech, P2 | Nova 2 Sonic | Amazon Bedrock |

## AWS platform

| Layer | Service |
|---|---|
| Auth | **Amazon Cognito** user pool. Its JWTs authorise both API Gateway and AgentCore. |
| Agents | **Strands Agents** (AWS open source) on **Amazon Bedrock AgentCore**: Runtime for HTTP and WebSocket, Gateway for MCP tools, Memory, Observability |
| Capture pipeline | **AWS Step Functions** + **Amazon EventBridge** (S3 upload triggers it) + **AWS Lambda** container (ffmpeg) |
| REST API | **Amazon API Gateway** (Cognito authorizer) + **AWS Lambda** (Python) |
| Database | **Amazon Aurora PostgreSQL Serverless v2**: Data API, scale-to-zero, `pgvector`, `pg_trgm` |
| Media and recipe files | **Amazon S3**, versioned |
| Secrets | **AWS Secrets Manager**: the Jev API key |
| Monitoring and cost | **Amazon CloudWatch**, AgentCore Observability, a per-call cost ledger table, **AWS Budgets** |
| Infrastructure as code | **AWS CDK** (Python), plus the AgentCore starter toolkit CLI |
| Region | **us-east-1**, for everything |

## Backend

| | Choice |
|---|---|
| Language | Python 3.12, packaged with **uv** |
| AWS SDK | boto3 (Bedrock Runtime Converse, InvokeModel and StartAsyncInvoke; SageMaker Runtime; Transcribe; Polly; RDS Data API) |
| Agent framework | `strands-agents` + `bedrock-agentcore` |
| Web/WebSocket server for AgentCore containers | FastAPI + uvicorn (`/ping`, `/invocations`, `/ws` on port 8080) |
| Streaming ASR client | `amazon-transcribe` |
| Media | ffmpeg (concat, vidstab stabilisation, audio extraction), yt-dlp for YouTube import (P1) |
| Computer vision and maths | NumPy, OpenCV (headless), ImageHash, Pillow |
| Validation | Pydantic v2, generated from the JSON Schemas in `schemas/`; `jsonschema` |
| Tests and lint | pytest, ruff |

## Android (perception SDK + app)

| | Choice |
|---|---|
| Language and UI | Kotlin, Jetpack Compose. Theme: beige, umber and amber. |
| AR and depth | **ARCore**: plane detection, Raw Depth API with confidence, pose, intrinsics |
| Hands and objects | **MediaPipe Tasks**: Hand Landmarker, Object Detector (EfficientDet-Lite). P2: a custom Indian-kitchen detector trained on SageMaker and exported to TFLite. |
| Audio events | **YAMNet** (TensorFlow Lite) |
| Camera | ARCore session camera (CameraX for non-AR screens) |
| Networking | OkHttp WebSocket, using the binary-chunk protocol in `schemas/live_protocol.schema.json` |
| Auth | AWS Amplify Auth (Cognito) |
| Playback | Media3 / ExoPlayer for mom's clips and Polly audio |

## Contracts and data (already in this repo)

- `schemas/recipe_graph.schema.json`: the canonical recipe (steps as a DAG, evidence, per-step checks).
- `schemas/kitchen_state.schema.json`: on-device perception output.
- `schemas/live_protocol.schema.json`: the live WebSocket messages.
- `db/migrations/0001_init.sql`: the Aurora schema.
- `db/seeds/*.yaml`: the andaaz unit ontology, ingredients (with hi/kn/mr/ta/te synonyms), utensils, techniques and festive dishes.

## Dev tooling

| | Choice |
|---|---|
| Repo and CI | GitHub, with GitHub Actions running pytest and schema validation |
| AI coding tools | Claude Code (must be declared in the hackathon writeup) |
| Demo | A 3-minute YouTube video (unlisted) |
