"""Load the fixture's immutable source bytes through the same S3 API used for reads."""
import hashlib
import json
import os
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError, EndpointConnectionError

root = Path(__file__).resolve().parents[1]
sources = json.loads((root / "fixtures/demo_bundle.json").read_text("utf-8"))["sources"]
# The study's raw notes and measurements are also opened in the source viewer.
sources.append({
    "storage_key": "fixtures/physical/study-v1.json",
    "sha256": "c4636dc15ba004065609924b9b7bcaf7df0b507f6f327c08bc2c794c7c6662af",
})
bucket = os.environ["S3_BUCKET"]
s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name="us-east-1")

for attempt in range(30):
    try:
        buckets = s3.list_buckets()["Buckets"]
        if all(entry["Name"] != bucket for entry in buckets):
            s3.create_bucket(Bucket=bucket)
        break
    except (EndpointConnectionError, ClientError):
        if attempt == 29:
            raise
        time.sleep(2)

for source in sources:
    key = source["storage_key"]
    content = (root / key).read_bytes()
    if hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise ValueError(f"Local source hash mismatch for {key}")
    try:
        s3.head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        s3.put_object(Bucket=bucket, Key=key, Body=content)
    stored = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    if stored != content:
        raise ValueError(f"Stored source hash mismatch for {key}")
    print(f"Verified {key} ({len(stored)} bytes)")
