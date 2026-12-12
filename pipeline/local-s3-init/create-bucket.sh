#!/bin/sh
# LocalStack ready-hook: make sure the bucket in .env.example exists (idempotent).
awslocal s3 mb s3://damg7245-codeofduty3 || true
