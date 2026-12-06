#!/bin/sh
# LocalStack ready-hook: make sure the bronze bucket exists (idempotent).
awslocal s3 mb s3://loansight-team10-data || true
