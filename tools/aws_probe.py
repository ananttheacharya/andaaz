"""Which AWS services can this account and identity actually use? One tiny call per service, no lasting resources.

    uv run python tools/aws_probe.py                       # default credentials, ap-southeast-2
    AWS_PROFILE=admin uv run python tools/aws_probe.py     # the project owner's login: shows what the plan allows

Each line is one of:
  OK        the call worked
  ALLOWED   the action is allowed; it failed only on the fake input we gave it (nothing was created)
  IAM       this identity has no permission (the project owner can add it)
  PLAN      blocked by the account plan or an AWS-owned SCP (nobody on the team can change it)
  OTHER     anything else: read the message
"""

from __future__ import annotations

import io
import os
import sys
from collections.abc import Callable
from typing import Any

import boto3

REGION = os.environ.get("ANDAAZ_PROBE_REGION", "ap-southeast-2")
FAKE_ROLE = "arn:aws:iam::000000000000:role/andaaz-probe-does-not-exist"


def classify(message: str) -> str:
    if "service control policy" in message or "Operation not allowed" in message or "SubscriptionRequired" in message:
        return "PLAN"
    if "no identity-based policy" in message or "not authorized to perform" in message:
        return "IAM"
    return "OTHER"


def probe(label: str, fn: Callable[[], Any], *, allowed_if: tuple[str, ...] = ()) -> str:
    try:
        out = fn()
        print(f"OK       {label}: {str(out)[:80]}")
        return "OK"
    except Exception as exc:  # noqa: BLE001 -- every failure is a result here
        msg = str(exc)
        kind = classify(msg)
        if kind == "OTHER" and any(s in msg for s in allowed_if):
            kind = "ALLOWED"
        print(f"{kind:<8} {label}: {type(exc).__name__}: {msg[:160]}")
        return kind


def _jpeg() -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (320, 240), "white")
    ImageDraw.Draw(img).text((20, 100), "HALDI 1 TSP", fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def main() -> int:
    c = lambda service: boto3.client(service, region_name=REGION)  # noqa: E731
    jpg = _jpeg()
    print(f"identity: {boto3.client('sts', region_name=REGION).get_caller_identity()['Arn']}  region: {REGION}\n")

    print("-- storage and voice")
    probe("s3 list_buckets", lambda: len(c("s3").list_buckets()["Buckets"]))
    probe("polly synthesize Kajal", lambda: len(c("polly").synthesize_speech(
        Text="namaste", OutputFormat="mp3", VoiceId="Kajal", Engine="neural", LanguageCode="hi-IN")["AudioStream"].read()))

    print("-- speech (Transcribe replacements)")
    probe("transcribe list_vocabularies", lambda: c("transcribe").list_vocabularies(MaxResults=1))
    probe("sagemaker list_endpoints", lambda: len(c("sagemaker").list_endpoints()["Endpoints"]))
    probe("sagemaker create_model (fake role, creates nothing)", lambda: c("sagemaker").create_model(
        ModelName="andaaz-probe", ExecutionRoleArn=FAKE_ROLE,
        PrimaryContainer={"Image": "763104351884.dkr.ecr.ap-southeast-2.amazonaws.com/huggingface-pytorch-inference:latest"}),
        allowed_if=("role", "Role", "ExecutionRoleArn", "Could not", "not valid"))
    probe("sagemaker create_endpoint_config serverless (no such model)", lambda: c("sagemaker").create_endpoint_config(
        EndpointConfigName="andaaz-probe", ProductionVariants=[{
            "VariantName": "v", "ModelName": "andaaz-probe-missing",
            "ServerlessConfig": {"MemorySizeInMB": 6144, "MaxConcurrency": 1}}]),
        allowed_if=("Could not find model", "does not exist", "ValidationException"))
    probe("lexv2 list_bots", lambda: len(c("lexv2-models").list_bots()["botSummaries"]))

    print("-- vision (Bedrock Nova replacements)")
    probe("rekognition detect_labels", lambda: [x["Name"] for x in c("rekognition").detect_labels(
        Image={"Bytes": jpg}, MaxLabels=3)["Labels"]])
    probe("rekognition detect_text", lambda: [x["DetectedText"] for x in c("rekognition").detect_text(
        Image={"Bytes": jpg})["TextDetections"]][:3])
    probe("textract detect_document_text", lambda: len(c("textract").detect_document_text(Document={"Bytes": jpg})["Blocks"]))

    print("-- language")
    probe("translate hi->en", lambda: c("translate").translate_text(
        Text="दो चम्मच चीनी डालो", SourceLanguageCode="hi", TargetLanguageCode="en")["TranslatedText"])
    probe("comprehend detect_dominant_language", lambda: c("comprehend").detect_dominant_language(
        Text="do chammach cheeni daalo")["Languages"][:1])

    print("-- bedrock (for completeness)")
    probe("bedrock converse nova-2-lite", lambda: c("bedrock-runtime").converse(
        modelId="global.amazon.nova-2-lite-v1:0", messages=[{"role": "user", "content": [{"text": "ok?"}]}],
        inferenceConfig={"maxTokens": 5})["output"]["message"]["content"][0]["text"])

    print("-- compute and data")
    probe("lambda list_functions", lambda: len(c("lambda").list_functions()["Functions"]))
    probe("dynamodb list_tables", lambda: c("dynamodb").list_tables()["TableNames"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
