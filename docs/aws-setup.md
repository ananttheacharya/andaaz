# AWS setup (owner: D)

Everything runs in **us-east-1**, a single region. The reasons:
- Pegasus 1.5 is served through the `us.` profile, and the S3 bucket must be in the calling Region.
- Marengo 3.0's base model is in us-east-1.
- Nova 2 Lite, Astra, AgentCore, Transcribe for Indian languages, Polly and Aurora are all here.
- It has the best SageMaker GPU stock.

## 1. Account and CLI

1. Create a fresh AWS account (new accounts get up to $200 in credits). Enable MFA on root.
2. Create an IAM user `andaaz-dev`, or use IAM Identity Center, with AdministratorAccess for the hackathon only.
3. Configure the CLI profile:
   ```bash
   aws configure --profile bharat-builds   # region us-east-1, output json
   export AWS_PROFILE=bharat-builds
   aws sts get-caller-identity
   ```
   Note: the local AWS CLI is v1 (1.46). v2 is recommended but not required, since boto3 does the work.

## 2. Guardrails
- Billing → Budgets: monthly cost budget with alerts at **$50 / $150 / $250**, sent to the team's emails.
- Billing → Credits: apply the hackathon credits. Check whether **AWS Marketplace** charges are eligible; Pegasus, Sarvam and Deepgram are billed through Marketplace.
- If you need more credits, submit https://www.wemakedevs.org/forms/winter-hacks-credits-request

## 3. Bedrock model access (console → Bedrock → Model access, us-east-1)
| Model | Invoke ID we use | Notes |
|---|---|---|
| TwelveLabs Pegasus 1.5 | `us.twelvelabs.pegasus-1-5-v1:0` | Cross-region only. S3 bucket **must** be in us-east-1. Marketplace-billed |
| TwelveLabs Marengo Embed 3.0 | `us.twelvelabs.marengo-embed-3-0-v1:0` (sync) / `twelvelabs.marengo-embed-3-0-v1:0` (async) | Async for video |
| Amazon Nova 2 Lite | `us.amazon.nova-2-lite-v1:0` | Video, image and text input; no structured-output mode, so we force JSON through a single required tool |
| OpenAI GPT-6.3 Astra | `us.openai.gpt-6.3-astra` | Text and image only on Bedrock; strict JSON schema on Converse |
| Amazon Titan Text Embeddings V2 | `amazon.titan-embed-text-v2:0` | 1024-d, for recipe search (P2) |

Verify each one with the matching `spikes/s*.py` script.

## 4. AWS Marketplace (SageMaker model packages)
- **Sarvam: Speech To Text (Saaras v3)**, `prodview-6a2ei6d2iimli`.
  - Real-time endpoint on `ml.g6e.*`, about $4/hr software plus instance cost.
  - ≤30 s per request; longer audio goes over WebSocket streaming.
- **Deepgram: Nova-3 Multilingual STT**, the *batch/pre-recorded* listing.
  - Recommended instance `ml.g6.2xlarge`, about $1.2/hr, plus $0.31 per audio hour.
  - `InvokeEndpoint` ≤25 MB per request.
- Subscribe, accept the terms, and note each model package ARN in `.env`.

## 5. Service Quotas (SageMaker, us-east-1). Request today
- `ml.g6e.xlarge for endpoint usage` ≥ 1 (Saaras)
- `ml.g6.2xlarge for endpoint usage` ≥ 1 (Deepgram)
- `ml.g6.xlarge for endpoint usage` ≥ 1 (geometry container; CPU fallback is `ml.m7i.2xlarge`)
- Bedrock: if spikes hit throttling, request higher tokens-per-minute for Astra and Nova 2 Lite.

**Cost rule:** SageMaker endpoints are created by `tools/cli.py endpoints up` and **deleted** after 15 minutes idle. Never leave a GPU endpoint running overnight.

## 6. Core infrastructure
```bash
cd infra
uv venv && uv pip install -r requirements.txt
npx aws-cdk@2 bootstrap aws://<acct>/us-east-1
npx aws-cdk@2 deploy AndaazData      # S3 media bucket, Cognito user pool, Aurora PG Serverless v2 (Data API)
```
Then apply the schema. Use the Data API, so no VPC access is needed:
```bash
uv run python tools/cli.py db migrate      # runs db/migrations/*.sql via rds-data
uv run python tools/cli.py db seed         # loads db/seeds/*.yaml
```

## 7. Secrets
- `andaaz/db`: created by CDK. It is the Aurora secret used by the Data API.
- `andaaz/deepgram`: only if the Marketplace image needs a license key.

## 8. AgentCore
Use the starter toolkit, `pip install bedrock-agentcore-starter-toolkit`:
```bash
cd services/agents/live_companion
agentcore configure -e src/andaaz_live/app.py --authorizer-config '{"customJWTAuthorizer": {...cognito discovery URL...}}'
agentcore launch
```
- See `spikes/s6_agentcore_ws/README.md` for the WebSocket handshake. The JWT goes in the `Authorization: Bearer` header.
- Session limits:
  - 60-minute streams: the client reconnects with the same session ID.
  - 15-minute idle timeout: send pings.
  - **Frame limit 32–64 KB:** chunk payloads to 28 KB or less.
