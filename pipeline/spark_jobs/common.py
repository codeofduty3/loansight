"""Shared Spark-job helpers: the SparkSession (S3/s3a settings from the
environment) and the Hadoop FileSystem wrapper the silver and gold jobs use
for their write-to-temp-then-swap moves."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pyspark.sql import SparkSession


class Fs:
    """Hadoop FileSystem operations that work the same on s3a:// (the lake)
    and file:// (the integration tests), so jobs never need boto3/os."""

    def __init__(self, spark: SparkSession, root_uri: str):
        self.jvm = spark._jvm
        self._path = self.jvm.org.apache.hadoop.fs.Path
        self.fs = self._path(root_uri).getFileSystem(spark._jsc.hadoopConfiguration())

    def path(self, uri: str):
        return self._path(uri)

    def exists(self, uri: str) -> bool:
        return self.fs.exists(self.path(uri))

    def delete(self, uri: str) -> None:
        self.fs.delete(self.path(uri), True)

    def replace(self, tmp_uri: str, live_uri: str) -> None:
        """Move a finished tmp directory into place (the swap)."""
        live = self.path(live_uri)
        self.fs.delete(live, True)
        self.fs.mkdirs(live.getParent())
        if not self.fs.rename(self.path(tmp_uri), live):
            raise RuntimeError(f"rename failed: {tmp_uri} -> {live_uri}")

    def move_files_into(self, tmp_uri: str, live_uri: str) -> int:
        """Append: move the tmp directory's data files into the live partition.
        Spark part-file names contain a per-job UUID, so they never collide."""
        live = self.path(live_uri)
        self.fs.mkdirs(live)
        moved = 0
        for status in self.fs.listStatus(self.path(tmp_uri)):
            name = status.getPath().getName()
            if name.startswith("_"):  # _SUCCESS marker
                continue
            if not self.fs.rename(status.getPath(), self._path(live, name)):
                raise RuntimeError(f"rename failed: {name} -> {live_uri}")
            moved += 1
        self.fs.delete(self.path(tmp_uri), True)
        return moved

    def read_json(self, uri: str) -> dict | None:
        if not self.exists(uri):
            return None
        stream = self.fs.open(self.path(uri))
        try:
            text = self.jvm.org.apache.commons.io.IOUtils.toString(stream, "UTF-8")
        finally:
            stream.close()
        return json.loads(text)

    def write_json(self, uri: str, body: dict) -> None:
        self.fs.mkdirs(self.path(uri).getParent())
        out = self.fs.create(self.path(uri), True)
        try:
            out.write(bytearray(json.dumps(body, indent=2, default=str).encode()))
        finally:
            out.close()


def build_spark(app_name: str) -> SparkSession:
    b = SparkSession.builder.appName(app_name)
    b = b.config("spark.sql.session.timeZone", "UTC")
    b = b.config("spark.hadoop.fs.s3a.impl", "org.apache.hadoop.fs.s3a.S3AFileSystem")
    b = b.config("spark.hadoop.fs.s3a.fast.upload", "true")
    # Fewer renames when committing output to S3 (S3 is strongly consistent).
    b = b.config("spark.hadoop.mapreduce.fileoutputcommitter.algorithm.version", "2")
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    b = b.config("spark.hadoop.fs.s3a.endpoint.region", region)
    # Parquet reads seek instead of streaming; "random" skips the read-ahead
    # S3A does for sequential files. Default unchanged ("normal", adaptive):
    # issue #19 asks to measure on a late gold build before adopting it.
    fadvise = os.getenv("S3A_INPUT_FADVISE", "").strip()
    if fadvise:
        b = b.config("spark.hadoop.fs.s3a.experimental.input.fadvise", fadvise)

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
