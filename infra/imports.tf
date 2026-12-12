# Resources first created by hand with bootstrap/dvc_access.sh (now deleted), taken over by Terraform
# in I1 (#38). Import blocks run once, on the first apply; they do nothing after that. Delete this
# file in the PR after that apply: on a fresh account these resources don't exist yet and the
# blocks would fail.

locals {
  account = "910869613869"
}

import {
  to = aws_iam_openid_connect_provider.github
  id = "arn:aws:iam::${local.account}:oidc-provider/token.actions.githubusercontent.com"
}

import {
  to = aws_iam_role.ci_dvc_read
  id = "loansight-ci-dvc-read"
}

import {
  to = aws_iam_role_policy.ci_dvc_read
  id = "loansight-ci-dvc-read:LoansightDvcRead"
}

import {
  to = aws_iam_policy.dvc_push
  id = "arn:aws:iam::${local.account}:policy/LoansightDvcPush"
}

import {
  to = aws_iam_group.dvc_writers
  id = "loansight-dvc-writers"
}

import {
  to = aws_iam_group_policy_attachment.dvc_writers
  id = "loansight-dvc-writers/arn:aws:iam::${local.account}:policy/LoansightDvcPush"
}

import {
  for_each = toset(["jashkahan", "jsepulveda1818"])
  to       = aws_iam_user_group_membership.team[each.key]
  id       = "${each.key}/loansight-dvc-writers"
}
