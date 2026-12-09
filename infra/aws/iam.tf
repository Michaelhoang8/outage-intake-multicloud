# IAM Roles for Service Accounts (IRSA): each Kubernetes service account assumes its own role.
# The API has no role at all because it never touches the queue.

locals {
  workloads = {
    relay = {
      service_account = "outage-relay"
      actions         = ["sqs:SendMessage", "sqs:GetQueueAttributes", "sqs:GetQueueUrl"]
    }
    worker = {
      service_account = "outage-worker"
      actions = [
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:ChangeMessageVisibility",
        "sqs:GetQueueAttributes",
        "sqs:GetQueueUrl",
      ]
    }
  }
}

data "aws_iam_policy_document" "trust" {
  for_each = local.workloads
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [var.eks_oidc_provider_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${var.eks_oidc_issuer}:sub"
      values   = ["system:serviceaccount:${var.k8s_namespace}:${each.value.service_account}"]
    }
    condition {
      test     = "StringEquals"
      variable = "${var.eks_oidc_issuer}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "workload" {
  for_each             = local.workloads
  name                 = "${local.name}-${each.key}"
  assume_role_policy   = data.aws_iam_policy_document.trust[each.key].json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "queue_access" {
  for_each = local.workloads
  statement {
    sid       = "ReportsQueue"
    actions   = each.value.actions
    resources = [aws_sqs_queue.reports.arn]
  }
}

resource "aws_iam_role_policy" "queue_access" {
  for_each = local.workloads
  name     = "reports-queue"
  role     = aws_iam_role.workload[each.key].id
  policy   = data.aws_iam_policy_document.queue_access[each.key].json
}
