#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 EC2 server.
# Run as the ubuntu user from inside the project folder:  bash deploy/ec2/setup.sh
set -euo pipefail

if ! command -v docker >/dev/null 2>&1; then
  echo ">> Installing Docker (engine + compose plugin)"
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

cd "$(dirname "$0")/../.."
if [ ! -f .env ]; then
  cp .env.example .env
  # Files written by the containers belong to the ubuntu user.
  sed -i "s/^AIRFLOW_UID=.*/AIRFLOW_UID=$(id -u)/" .env
  # The server's IAM role gives S3 access, so no keys are stored on disk.
  sed -i "s/^AWS_ACCESS_KEY_ID=.*/AWS_ACCESS_KEY_ID=/; s/^AWS_SECRET_ACCESS_KEY=.*/AWS_SECRET_ACCESS_KEY=/" .env
  # A random secret for Airflow's internal tokens.
  sed -i "s/^AIRFLOW_JWT_SECRET=.*/AIRFLOW_JWT_SECRET=$(openssl rand -hex 32)/" .env
  echo ">> Created .env. Edit it now: set S3_BUCKET and AWS_DEFAULT_REGION (and FANNIE_* if using the API)."
fi
mkdir -p data/shared/drop/fannie_mae logs

echo ">> Checking S3 access through the server's IAM role"
if curl -s -m 3 -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60" >/dev/null; then
  echo "   EC2 metadata reachable (IAM role credentials will be used)."
fi

echo
echo "Done. Log out and back in once (so the docker group applies), then run:"
echo "   docker compose up -d --build"
