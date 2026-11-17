import os

import boto3


def client():
    # Credentials come from AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY via boto3's default chain.
    # Unset S3_ENDPOINT_URL (None) means real S3.
    return boto3.client("s3", endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None)
