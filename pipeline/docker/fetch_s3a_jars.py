"""Build-time helper: resolve hadoop-aws (and its AWS SDK bundle) for the Hadoop
version bundled with PySpark, so Spark can read/write s3a:// paths.

Uses Spark's own Ivy resolution (same as `spark-submit --packages`), so the
matching AWS SDK version is picked automatically. Jars are copied to argv[1].
"""

import glob
import os
import re
import shutil
import sys

import pyspark
from pyspark.sql import SparkSession

out_dir = sys.argv[1]
jars_dir = os.path.join(os.path.dirname(pyspark.__file__), "jars")
hadoop = next(
    re.search(r"hadoop-client-api-(.+)\.jar", os.path.basename(p)).group(1)
    for p in glob.glob(os.path.join(jars_dir, "hadoop-client-api-*.jar"))
)
print(f"PySpark {pyspark.__version__} bundles Hadoop {hadoop}; resolving hadoop-aws:{hadoop}")

# S108: runs once inside the Docker image build, where /tmp is the build container's own.
ivy = "/tmp/ivy"  # noqa: S108
spark = (
    SparkSession.builder.master("local[1]")
    .config("spark.jars.packages", f"org.apache.hadoop:hadoop-aws:{hadoop}")
    .config("spark.jars.ivy", ivy)
    .getOrCreate()
)
spark.stop()

os.makedirs(out_dir, exist_ok=True)
present = set(os.listdir(jars_dir))
for jar in glob.glob(os.path.join(ivy, "jars", "*.jar")):
    name = os.path.basename(jar)
    target = name.split("_", 1)[-1]  # ivy names jars group_artifact-version.jar
    if target not in present:
        shutil.copy(jar, os.path.join(out_dir, target))
        print("added", target)
shutil.rmtree(ivy, ignore_errors=True)
