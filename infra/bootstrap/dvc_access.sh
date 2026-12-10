#!/usr/bin/env bash
# Give the team and CI access to the LoanSight DVC remote, s3://damg7245-codeofduty3/loansight/dvc/.
# Run once, by hand, as an admin of account 910869613869 (aws login). Safe to rerun: existing
# resources are left as they are. I1 (#38) should import these into Terraform (github_oidc.tf, iam).
#
# Creates:
#   policy LoansightDvcPush       list, read, write (no delete) under loansight/dvc/
#   group  loansight-dvc-writers  with that policy; Kahan and Julio added
#   OIDC provider                 token.actions.githubusercontent.com (GitHub Actions)
#   role   loansight-ci-dvc-read  read-only on loansight/dvc/, assumable only by codeofduty3/loansight
#   repo variable AWS_CI_ROLE_ARN the role's ARN, which turns on the fixture pull in CI
# The bucket policy and the lantern/ resources are not touched.
set -euo pipefail

ACCOUNT=910869613869
BUCKET=damg7245-codeofduty3
PREFIX=loansight/dvc
REPO=codeofduty3/loansight
# The repo uses GitHub's immutable OIDC subject (owner and repo IDs in the sub claim):
#   gh api repos/codeofduty3/loansight/actions/oidc/customization/sub
# The plain name form is kept in case that setting is turned off.
SUB_IMMUTABLE="repo:codeofduty3@333109906/loansight@1483809169"
USERS=(jashkahan jsepulveda1818)
GROUP=loansight-dvc-writers
ROLE=loansight-ci-dvc-read
OIDC=token.actions.githubusercontent.com

[ "$(aws sts get-caller-identity --query Account --output text)" = "$ACCOUNT" ] || {
  echo "sign in to account $ACCOUNT first (aws login)" >&2
  exit 1
}

list='{"Sid":"ListLoansightDvc","Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::'$BUCKET'",
 "Condition":{"StringLike":{"s3:prefix":["'$PREFIX'","'$PREFIX'/*"]}}}'
push='{"Version":"2012-10-17","Statement":['$list',
 {"Sid":"ReadWriteLoansightDvcObjects","Effect":"Allow",
  "Action":["s3:GetObject","s3:PutObject","s3:AbortMultipartUpload","s3:ListMultipartUploadParts"],
  "Resource":"arn:aws:s3:::'$BUCKET'/'$PREFIX'/*"}]}'
read='{"Version":"2012-10-17","Statement":['$list',
 {"Sid":"ReadLoansightDvcObjects","Effect":"Allow","Action":"s3:GetObject",
  "Resource":"arn:aws:s3:::'$BUCKET'/'$PREFIX'/*"}]}'
trust='{"Version":"2012-10-17","Statement":[{"Effect":"Allow",
 "Principal":{"Federated":"arn:aws:iam::'$ACCOUNT':oidc-provider/'$OIDC'"},
 "Action":"sts:AssumeRoleWithWebIdentity",
 "Condition":{"StringEquals":{"'$OIDC':aud":"sts.amazonaws.com"},
  "StringLike":{"'$OIDC':sub":["'$SUB_IMMUTABLE':*","repo:'$REPO':*"]}}}]}'

policy_arn="arn:aws:iam::$ACCOUNT:policy/LoansightDvcPush"
if ! aws iam get-policy --policy-arn "$policy_arn" >/dev/null 2>&1; then
  aws iam create-policy --policy-name LoansightDvcPush \
    --description "LoanSight DVC remote: list, read, write (no delete) under $PREFIX/" \
    --policy-document "$push" >/dev/null
fi
aws iam get-group --group-name "$GROUP" >/dev/null 2>&1 || aws iam create-group --group-name "$GROUP" >/dev/null
aws iam attach-group-policy --group-name "$GROUP" --policy-arn "$policy_arn"
for u in "${USERS[@]}"; do aws iam add-user-to-group --group-name "$GROUP" --user-name "$u"; done
echo "group $GROUP: $(aws iam get-group --group-name "$GROUP" --query 'Users[].UserName' --output text)"

oidc_arn="arn:aws:iam::$ACCOUNT:oidc-provider/$OIDC"
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$oidc_arn" >/dev/null 2>&1 ||
  aws iam create-open-id-connect-provider --url "https://$OIDC" --client-id-list sts.amazonaws.com >/dev/null
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --max-session-duration 3600 \
    --description "GitHub Actions in $REPO: read the DVC remote" \
    --assume-role-policy-document "$trust" >/dev/null
fi
# Rerunning updates the trust policy of a role that already exists.
aws iam update-assume-role-policy --role-name "$ROLE" --policy-document "$trust"
aws iam put-role-policy --role-name "$ROLE" --policy-name LoansightDvcRead --policy-document "$read"
role_arn=$(aws iam get-role --role-name "$ROLE" --query Role.Arn --output text)
echo "role: $role_arn"

gh variable set AWS_CI_ROLE_ARN --repo "$REPO" --body "$role_arn"
echo "repo variable AWS_CI_ROLE_ARN set; CI now pulls the fixture for the common tests"
