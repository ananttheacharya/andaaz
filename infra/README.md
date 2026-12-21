# Deploying the `andaaz` stack

`infra/andaaz-stack.yaml` makes the Cognito user pool + Android app client, an EC2 instance
running the API (systemd, port 8000, Elastic IP), its IAM role, and (if given a key) the Sarvam
secret in Secrets Manager. `infra/package.py` uploads the committed code to S3 and can trigger the
server to pick it up.

## Current deployed state (21 Dec 2026)

Checked on 21 Dec 2026 around 08:30–09:00 IST with read-only AWS calls, the live `/health` endpoint, two test
accounts and the v1.0.6 app on an emulator. Identifiers are placeholders on purpose (public repo). **The template
alone does not reproduce production:** the parts marked *manual* below were set up by hand and must exist first.

### What is live

| Piece | Live today | How it got there |
|---|---|---|
| Region | `ap-southeast-2` (Sydney). An org SCP denies every other region for the team's keys. | account setting |
| Android app | Kotlin + Jetpack Compose, CameraX + OpenCV on the phone, ARCore optional. Release [v1.0.6](https://github.com/ananttheacharya/andaaz/releases/tag/v1.0.6). | GitHub release |
| API | FastAPI (`tools/api.py`) on one EC2 `t3.micro` (`andaaz-api`, Elastic IP, 2 GB swap), plain HTTP on port 8000, systemd. `/health` = `{"ok":true,"mock":false,"no_bedrock":false,"nova_text_only":true,"auth":true}`. | template |
| Code on the server | Package built from commit `b2d1d86` of `claude/share-links-plan` (deployed 21 Dec ~09:44 IST: finalize keeps live-mode checks, Gemini Live fixes). Rollback packages `deploy/andaaz-prev-20261221-{finalize,gemini,gemini2,gemini3}.tgz`, newest last; env-file backups `andaaz.env-20261221-{finalize,gemini,gemini3}` in `/opt/andaaz/backup/`. | manual (S3 + `andaaz-update`) |
| Sign-in | Cognito user pool `andaaz-users` + app client `andaaz-android`: self sign-up on, email is the username, 6-digit email code, password 8+ characters with a number, no client secret, `USER_PASSWORD_AUTH` + SRP + refresh, user-existence errors hidden, MFA off, Cognito's own email (about 50 emails a day). No Google or other social sign-in. | template |
| Storage | S3 bucket `andaaz-media-<account-id>-ap-southeast-2`: `deploy/` (code packages and the `andaaz-prev-*` rollback packages), `api/` (copy of each recipe's files), `captures/`, `cache/`, `demo-voice/`. Working copy on the instance's disk at `/opt/andaaz/data`. | **manual** (bucket must exist before deploy) |
| Speech | Sarvam Saaras v3 (W4) through Sarvam's API; key in Secrets Manager `andaaz/sarvam-api-key`. Without the key, `andaaz-update` turns Sarvam off and only captions and on-device geometry run, so videos without spoken captions give thin recipes. Last checked on a real upload 20 Dec. | template parameter + manual key |
| Recipe model | Amazon Nova 2 Lite on Bedrock, text only (`ANDAAZ_NOVA_TEXT_ONLY=1`): enrichment and the after-answers finalize. **Verified 21 Dec 08:51 IST:** a page import finished with finalize `applied`. | **manual** (model access, env overrides, IAM policy) |
| Voice lines | Amazon Polly, voice Kajal, for step and question audio (`ANDAAZ_ENABLE_POLLY=1`). Last checked 20 Dec. | template |
| Live voice companion | **Gemini Live**, `gemini-2.5-flash-native-audio-preview-09-2025` on API version `v1alpha`, key in the server's env file (free tier). Nova 2 Sonic is skipped (`ANDAAZ_NOVA_SONIC=off`): it isn't offered in Sydney, has no cross-region profile, and the org SCP denies every other region. **Verified 21 Dec 09:45 IST** in the app: session up, speech streamed, still up after step changes. If Gemini fails, the app uses on-device speech. | manual (env file) |
| Whisper on SageMaker | **Off** (`EnableWhisper=0`). An experiment, not part of the demo path; no endpoint is running for it. | optional |
| Sharing | Private recipes, share links, the sign-in-free `/r/<token>` page. **Verified 21 Dec with two accounts:** owner shares, a second account accepts and sees it as shared, can't change it, turning the link off gives 410 while the member keeps the recipe. | code |

### What the template creates, and what must exist first

`andaaz-stack.yaml` creates: the Cognito pool and app client, the EC2 instance with its security group, Elastic
IP and instance profile, the server IAM role (S3 on the media bucket, Polly, SageMaker invoke, Rekognition,
Bedrock), and the Sarvam secret when a key is given.

Create these **before** deploying (none are in the template):

1. **AWS account in `ap-southeast-2`** with **Bedrock model access** for the two models the server uses:
   `global.amazon.nova-2-lite-v1:0` (enrichment, finalize) and `apac.amazon.nova-pro-v1:0` (reasoning model id;
   text-only mode makes about 3 Bedrock calls per recipe). Quota approval is outside the template; the team
   worked to about 20 requests a minute (*not verified today*).
2. **IAM roles:** `AndaazCloudFormationDeploy` (every create, update and delete of the stack needs
   `--role-arn` with it) and `AndaazOps` (lets an operator run `ssm:SendCommand` on the instance). The EC2
   instance role comes from the template, but the live role also has a **hand-applied inline policy,
   `AndaazNovaTextOnly`**, for the two Bedrock models. The template's own Bedrock statement was narrowed to
   match it but **has not been checked against the hand-applied one**.
3. **The S3 media bucket** (template parameter `MediaBucket`) and the code package at `deploy/andaaz.tgz` in it:
   the instance downloads and installs that package on first boot.
4. **Optional:** a Sarvam API key (stack parameter `SarvamApiKey`, never in the repo), a Gemini key for the cloud
   voice companion, a Whisper endpoint on SageMaker.

### Server environment (`/etc/andaaz.env`, names only)

| Kind | Variables |
|---|---|
| Required (written by the template's user data) | `AWS_REGION`, `ANDAAZ_API_DIR`, `ANDAAZ_API_MOCK=0`, `ANDAAZ_STORAGE_BACKEND=s3`, `ANDAAZ_MEDIA_BUCKET`, `ANDAAZ_BUCKET_OWNER`, `ANDAAZ_COGNITO_POOL_ID` and `ANDAAZ_COGNITO_CLIENT_ID` (both or neither; one alone stops the server starting) |
| **Live-only overrides, edited by hand, not in the template** | `ANDAAZ_API_NO_BEDROCK=0` (the template writes `1`), `ANDAAZ_NOVA_TEXT_ONLY=1`, `ANDAAZ_MODEL_NOVA_LITE`, `ANDAAZ_FAST_MODEL`, `ANDAAZ_MODEL_NOVA_PRO`, `ANDAAZ_REASONING_MODEL`; live voice (added 21 Dec): `GEMINI_API_KEY` (secret), `ANDAAZ_GEMINI_LIVE_MODEL`, `ANDAAZ_GEMINI_API_VERSION=v1alpha`, `ANDAAZ_NOVA_SONIC=off`, `ANDAAZ_VOICE_ENGINE=gemini` |
| Optional | `ANDAAZ_ENABLE_POLLY`, `ANDAAZ_POLLY_REGION`, `ANDAAZ_ENABLE_SAARAS` (recomputed by `andaaz-update` from whether the Sarvam secret exists), `ANDAAZ_SAARAS_BACKEND`, `ANDAAZ_ENABLE_WHISPER`, `ANDAAZ_SM_WHISPER_ENDPOINT`, `ANDAAZ_PUBLIC_BASE` (unset: share links use the server's own address) |
| Off in this deployment | `ANDAAZ_ENABLE_ASTRA`, `ANDAAZ_ENABLE_JEV`, `ANDAAZ_ENABLE_PEGASUS`, `ANDAAZ_ENABLE_MARENGO`, `ANDAAZ_ENABLE_TRANSCRIBE` (all `0`) |

The live file was **not read** for this write-up (it holds configuration only an operator should see). The
override list comes from the team's deploy notes (AGENTS.md, 20 Dec) and matches what `/health` reports.

### Deploy, update and roll back (the path used on 21 Dec)

1. **Back up** on the instance: `/opt/andaaz/backup/app-<date>-<tag>.tgz` (code, no `.venv`),
   `data-json-<date>-<tag>.tgz` (every recipe's JSON) and `andaaz.env-<date>-<tag>`. Copy the current
   `deploy/andaaz.tgz` in S3 to `deploy/andaaz-prev-<date>-<tag>.tgz`.
2. **Package** the commit: `uv run python infra/package.py` (uploads `deploy/andaaz.tgz`), or `git archive`
   of the commit without `android/` and `docs/`, uploaded to the same key.
3. **Update:** run `/usr/local/bin/andaaz-update` on the instance through SSM Run Command
   (`AWS-RunShellScript`) as `AndaazOps`. It downloads the package, installs it and restarts the service. A
   plain code update does not replace the instance. A change to the user data (the env file it writes, or
   `andaaz-update` itself) only takes effect through a stack update, which **may replace the instance**
   (*not tested*; the data on its disk would then come back only from the S3 `api/` copy).
4. **Check:** `curl <api>/health` shows `ok` and `auth: true`; `/recipes` without a token is 401; sign in with
   a test account and `/recipes` lists the two samples; a share link's `/r/<token>` page loads without sign-in;
   in the app, live mode starts and falls back to on-device speech.
5. **Roll back:** copy `deploy/andaaz-prev-<date>-<tag>.tgz` to `deploy/andaaz.tgz`, run `andaaz-update`,
   check `/health`. Only if recipe JSON must go back too: unpack `data-json-<date>-<tag>.tgz` into
   `/opt/andaaz/data` and `chown -R andaaz:andaaz` it. Per-deploy details: [docs/share-links.md](../docs/share-links.md).

### Not verified

- The contents of the hand-applied `AndaazNovaTextOnly` policy against the template's Bedrock statement.
- Bedrock quota numbers for this account.
- SSM beyond `AndaazOps` and the `AnantClaude` key (given SSM access on 21 Dec, used for the 09:29 deploy); the "Known gaps" below predate both and are kept for history.
- Whether a stack update replaces the instance, and memory headroom on `t3.micro` under a long video.
- Gemini Live's free-tier limits under several cooks at once.
- Plain HTTP: tokens travel unencrypted between the app and the server. HTTPS (CloudFront) is the next fix.

**Infra is frozen for the submission:** no stack or IAM changes after this pass. A further server deploy only
happens if a code fix needs it, followed by the checks in step 4.

## Deploy role (required)

The AWS console's forwarded credentials ("security token included in the request is invalid") and
`MadhavClaude`'s key (no CloudFormation/Cognito/IAM access) can't create or update this stack.
Deploy and update it with a dedicated service role:

    aws cloudformation deploy \
      --stack-name andaaz \
      --template-file infra/andaaz-stack.yaml \
      --region ap-southeast-2 \
      --role-arn arn:aws:iam::<account-id>:role/AndaazCloudFormationDeploy \
      --capabilities CAPABILITY_IAM \
      --parameter-overrides SarvamApiKey=<key, or omit to leave Sarvam speech off>

`AndaazCloudFormationDeploy` allows `cognito-idp`, `ec2` and `ssm:GetParameter(s)` in
`ap-southeast-2`; IAM on `role/andaaz-*` and `instance-profile/andaaz-*`; and Secrets Manager on
`andaaz/*`. **Every future update or delete of this stack needs the same `--role-arn`.**

Only Parth (or someone with his AWS login) can run this: the Sarvam key is a secret and must never
be sent through an agent — pass it directly on the machine doing the deploy.

## Known gaps (2026-12-20, before AndaazOps fixed SSM)

- **SSM Run Command is `AccessDenied`** for sending shell commands to the instance (cause not
  found — maybe the Free-plan SCP, maybe the agent's registration). Until it's fixed,
  `python infra/package.py --update <InstanceId>` can't run, and Session Manager's interactive
  shell may be affected too. A code update means: upload a new tarball to S3
  (`infra/package.py` without `--update`), then get `andaaz-update` to run again — currently only
  by replacing the instance (a stack update that changes user data), since user data itself only
  runs on first boot, not on a plain reboot.
- **EC2 instance type is capped by the Free plan**: it refuses anything but free-tier types
  (`t3.medium` → "not eligible for Free Tier"). Free-tier options in `ap-southeast-2`: `t3`/`t4g`
  `micro`/`small`, `c7i-flex.large` (4 GB), `m7i-flex.large` (8 GB). The stack defaults to
  `t3.micro`; don't raise it without checking with Parth first, since it changes the monthly free
  allowance used.
- **Memory is untested** beyond `t3.micro` + 2 GB swap: a full video run on that combination hasn't
  been exercised, because SSM is blocked. If it runs out of memory, report it rather than resizing
  the instance.
- Delete the whole stack when the work it's for is done — it needs the same `--role-arn`.
