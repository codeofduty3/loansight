"""Shared Spark setup: SparkSession with S3 (s3a) settings taken from the environment."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pyspark.sql import SparkSession


def build_spark(app_name: str) -> SparkSession:
    b = SparkSession.builder.appName(app_name)
    b = b.config("spark.sql.session.timeZone", "UTC")
    b = b.config("spark.hadoop.fs.s3a.impl", "org.apache.hadoop.fs.s3a.S3AFileSystem")
    b = b.config("spark.hadoop.fs.s3a.fast.upload", "true")
    # Fewer renames when committing output to S3 (S3 is strongly consistent).
    b = b.config("spark.hadoop.mapreduce.fileoutputcommitter.algorithm.version", "2")
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    b = b.config("spark.hadoop.fs.s3a.endpoint.region", region)

    # Pass the driver's credentials to the executors through Hadoop config.
    # (Spark redacts *access.key / *secret.key values in its UI.)
    key, secret = os.getenv("AWS_ACCESS_KEY_ID"), os.getenv("AWS_SECRET_ACCESS_KEY")
    if key and secret:
        b = b.config("spark.hadoop.fs.s3a.access.key", key)
        b = b.config("spark.hadoop.fs.s3a.secret.key", secret)
        token = os.getenv("AWS_SESSION_TOKEN")
        if token:
            b = b.config("spark.hadoop.fs.s3a.session.token", token)
            b = b.config(
                "spark.hadoop.fs.s3a.aws.credentials.provider",
                "org.apache.hadoop.fs.s3a.TemporaryAWSCredentialsProvider",
            )

    endpoint = os.getenv("S3_ENDPOINT_URL", "").strip()
    if endpoint:  # S3-compatible storage instead of AWS
        b = b.config("spark.hadoop.fs.s3a.endpoint", endpoint)
        b = b.config("spark.hadoop.fs.s3a.path.style.access", "true")
        b = b.config("spark.hadoop.fs.s3a.connection.ssl.enabled", str(endpoint.startswith("https")).lower())
    return b.getOrCreate()


def write_metrics(path: str, metrics: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(metrics, indent=2, default=str))


def local_uri(path: str) -> str:
    """Input files sit on the volume shared by the Airflow and Spark containers."""
    return path if "://" in path else f"file://{path}"
