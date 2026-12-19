"""Make, check and remove the SageMaker Whisper endpoint that W10 calls.

It runs the open-source Whisper model in AWS's Hugging Face inference container on a serverless
endpoint, so it costs only while it transcribes and needs no Transcribe or Bedrock access.

    python -m andaaz_capture.whisper_endpoint deploy --role-arn arn:aws:iam::<acct>:role/AndaazSageMakerRole
    python -m andaaz_capture.whisper_endpoint status
    python -m andaaz_capture.whisper_endpoint test path/to/clip.flac
    python -m andaaz_capture.whisper_endpoint delete

The role is a SageMaker execution role in the same account (it pulls the container from ECR and
the model from the Hugging Face Hub); the caller needs ``iam:PassRole`` on it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_NAME = "andaaz-whisper"
DEFAULT_MODEL = "openai/whisper-small"
DEFAULT_REGION = "ap-southeast-2"
# AWS's Hugging Face inference container (CPU; serverless endpoints have no GPU).
DLC_ACCOUNT = "763104351884"
DLC_TAG = "huggingface-pytorch-inference:2.1.0-transformers4.37.0-cpu-py310-ubuntu22.04"
MEMORY_MB = 3072  # this account's serverless quota (the AWS maximum is 6144)
MAX_CONCURRENCY = 2


def image_uri(region: str, tag: str = DLC_TAG) -> str:
    return f"{DLC_ACCOUNT}.dkr.ecr.{region}.amazonaws.com/{tag}"


def model_spec(name: str, role_arn: str, region: str, hf_model: str, image: str | None = None) -> dict[str, Any]:
    return {
        "ModelName": name,
        "ExecutionRoleArn": role_arn,
        "PrimaryContainer": {
            "Image": image or image_uri(region),
            "Environment": {
                "HF_MODEL_ID": hf_model,
                "HF_TASK": "automatic-speech-recognition",
                "MMS_DEFAULT_WORKERS_PER_MODEL": "1",
            },
        },
    }


def endpoint_config_spec(name: str, memory_mb: int = MEMORY_MB) -> dict[str, Any]:
    return {
        "EndpointConfigName": name,
        "ProductionVariants": [
            {
                "VariantName": "AllTraffic",
                "ModelName": name,
                "ServerlessConfig": {"MemorySizeInMB": memory_mb, "MaxConcurrency": MAX_CONCURRENCY},
            }
        ],
    }


def _exists(call: Any) -> bool:
    try:
        call()
        return True
    except Exception as err:  # ValidationException "Could not find ..."
        if "Could not find" in str(err) or "does not exist" in str(err):
            return False
        raise


def deploy(
    sm: Any, name: str, role_arn: str, region: str, hf_model: str, image: str | None, wait: bool,
    memory_mb: int = MEMORY_MB,
) -> str:
    if not _exists(lambda: sm.describe_model(ModelName=name)):
        sm.create_model(**model_spec(name, role_arn, region, hf_model, image))
        print(f"created model {name} ({hf_model})")
    if not _exists(lambda: sm.describe_endpoint_config(EndpointConfigName=name)):
        sm.create_endpoint_config(**endpoint_config_spec(name, memory_mb))
        print(f"created serverless endpoint config {name} ({memory_mb} MB)")
    if not _exists(lambda: sm.describe_endpoint(EndpointName=name)):
        sm.create_endpoint(EndpointName=name, EndpointConfigName=name)
        print(f"creating endpoint {name} (a few minutes)")
    return wait_for(sm, name) if wait else sm.describe_endpoint(EndpointName=name)["EndpointStatus"]


def wait_for(sm: Any, name: str, timeout_s: float = 1200, poll_s: float = 20) -> str:
    deadline = time.monotonic() + timeout_s
    while True:
        desc = sm.describe_endpoint(EndpointName=name)
        status = desc["EndpointStatus"]
        if status in ("InService", "Failed") or time.monotonic() > deadline:
            if status == "Failed":
                print(f"endpoint failed: {desc.get('FailureReason')}", file=sys.stderr)
            return status
        time.sleep(poll_s)


def delete(sm: Any, name: str) -> None:
    for label, call in [
        ("endpoint", lambda: sm.delete_endpoint(EndpointName=name)),
        ("endpoint config", lambda: sm.delete_endpoint_config(EndpointConfigName=name)),
        ("model", lambda: sm.delete_model(ModelName=name)),
    ]:
        try:
            call()
            print(f"deleted {label} {name}")
        except Exception as err:
            print(f"{label} {name}: {err}", file=sys.stderr)


def transcribe_file(runtime: Any, name: str, path: Path) -> Any:
    response = runtime.invoke_endpoint(
        EndpointName=name, ContentType="audio/x-flac", Accept="application/json", Body=path.read_bytes()
    )
    return json.loads(response["Body"].read())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["deploy", "status", "test", "delete"])
    parser.add_argument("audio", nargs="?", type=Path, help="a <= 30 s FLAC clip, for test")
    parser.add_argument("--name", default=os.environ.get("ANDAAZ_SM_WHISPER_ENDPOINT", DEFAULT_NAME))
    parser.add_argument("--region", default=os.environ.get("ANDAAZ_SM_REGION", DEFAULT_REGION))
    parser.add_argument("--role-arn", default=os.environ.get("ANDAAZ_SM_ROLE_ARN", ""))
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Hugging Face model id")
    parser.add_argument("--image", default=None, help="override the container image URI")
    parser.add_argument("--memory-mb", type=int, default=MEMORY_MB, help="serverless memory (1024-6144)")
    parser.add_argument("--no-wait", action="store_true")
    args = parser.parse_args(argv)

    import boto3

    sm = boto3.client("sagemaker", region_name=args.region)
    if args.command == "deploy":
        if not args.role_arn:
            parser.error("deploy needs --role-arn (or ANDAAZ_SM_ROLE_ARN)")
        status = deploy(sm, args.name, args.role_arn, args.region, args.model, args.image, not args.no_wait, args.memory_mb)
        print(f"{args.name}: {status}")
        return 0 if status in ("InService", "Creating") else 1
    if args.command == "status":
        print(f"{args.name}: {sm.describe_endpoint(EndpointName=args.name)['EndpointStatus']}")
        return 0
    if args.command == "test":
        if args.audio is None:
            parser.error("test needs an audio file")
        runtime = boto3.client("sagemaker-runtime", region_name=args.region)
        started = time.monotonic()
        print(json.dumps(transcribe_file(runtime, args.name, args.audio), ensure_ascii=False))
        print(f"{time.monotonic() - started:.1f} s", file=sys.stderr)
        return 0
    delete(sm, args.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
