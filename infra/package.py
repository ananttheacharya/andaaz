"""Package the committed code and put it where the EC2 server fetches it, then (optionally) update it.

    uv run python infra/package.py                 # upload s3://<bucket>/deploy/andaaz.tgz
    uv run python infra/package.py --update i-0abc # also run andaaz-update on the server (SSM)

Only committed files go in (``git archive HEAD``): commit first. Secrets never do: keys live in
Secrets Manager / the network proxy, not in the repo.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BUCKET = "andaaz-media-926663363479-ap-southeast-2"
DEFAULT_KEY = "deploy/andaaz.tgz"
REGION = "ap-southeast-2"


def build(out: Path) -> str:
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, check=True, capture_output=True, text=True).stdout.strip()
    # The Android app and docs are not needed on the server.
    subprocess.run(
        ["git", "archive", "--format=tar.gz", "-o", str(out), "HEAD", "--", ".", ":(exclude)android", ":(exclude)docs"],
        cwd=REPO, check=True,
    )
    return head


def update(instance_id: str) -> int:
    import boto3

    ssm = boto3.client("ssm", region_name=REGION)
    command = ssm.send_command(
        InstanceIds=[instance_id], DocumentName="AWS-RunShellScript",
        Parameters={"commands": ["/usr/local/bin/andaaz-update"]}, TimeoutSeconds=900,
    )["Command"]["CommandId"]
    while True:
        time.sleep(5)
        try:
            result = ssm.get_command_invocation(CommandId=command, InstanceId=instance_id)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if result["Status"] not in ("Pending", "InProgress", "Delayed"):
            print(result["Status"], result.get("StandardErrorContent", "")[-1500:], file=sys.stderr)
            return 0 if result["Status"] == "Success" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument("--key", default=DEFAULT_KEY)
    parser.add_argument("--update", metavar="INSTANCE_ID", help="run andaaz-update on this instance via SSM")
    parser.add_argument("--out", type=Path, help="also keep the package here")
    args = parser.parse_args(argv)
    import boto3

    with tempfile.TemporaryDirectory() as tmp:
        package = args.out or Path(tmp) / "andaaz.tgz"
        head = build(package)
        boto3.client("s3", region_name=REGION).upload_file(str(package), args.bucket, args.key)
        print(f"uploaded {head} ({package.stat().st_size // 1024} KB) to s3://{args.bucket}/{args.key}")
    return update(args.update) if args.update else 0


if __name__ == "__main__":
    raise SystemExit(main())
