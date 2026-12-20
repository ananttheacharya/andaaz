# Deploying the `andaaz` stack

`infra/andaaz-stack.yaml` makes the Cognito user pool + Android app client, an EC2 instance
running the API (systemd, port 8000, Elastic IP), its IAM role, and (if given a key) the Sarvam
secret in Secrets Manager. `infra/package.py` uploads the committed code to S3 and can trigger the
server to pick it up.

## Deploy role (required)

The AWS console's forwarded credentials ("security token included in the request is invalid") and
`MadhavClaude`'s key (no CloudFormation/Cognito/IAM access) can't create or update this stack.
Deploy and update it with a dedicated service role:

    aws cloudformation deploy \
      --stack-name andaaz \
      --template-file infra/andaaz-stack.yaml \
      --region ap-southeast-2 \
      --role-arn arn:aws:iam::926663363479:role/AndaazCloudFormationDeploy \
      --capabilities CAPABILITY_IAM \
      --parameter-overrides SarvamApiKey=<key, or omit to leave Sarvam speech off>

`AndaazCloudFormationDeploy` allows `cognito-idp`, `ec2` and `ssm:GetParameter(s)` in
`ap-southeast-2`; IAM on `role/andaaz-*` and `instance-profile/andaaz-*`; and Secrets Manager on
`andaaz/*`. **Every future update or delete of this stack needs the same `--role-arn`.**

Only Parth (or someone with his AWS login) can run this: the Sarvam key is a secret and must never
be sent through an agent — pass it directly on the machine doing the deploy.

## Known gaps (2026-12-20)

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
