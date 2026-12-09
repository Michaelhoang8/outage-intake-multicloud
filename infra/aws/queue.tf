locals {
  name = "outage-${var.environment}"
}

resource "aws_sqs_queue" "dlq" {
  name                      = "${local.name}-reports-dlq"
  message_retention_seconds = 1209600 # 14 days: time to investigate poison messages
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "reports" {
  name                       = "${local.name}-reports"
  visibility_timeout_seconds = var.visibility_timeout_seconds
  message_retention_seconds  = 345600 # 4 days
  receive_wait_time_seconds  = 10     # long polling by default
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = var.max_receive_count
  })
}

# Only the reports queue may use this DLQ.
# Skipped against the local emulator: moto does not store RedriveAllowPolicy, so the provider
# would wait forever for the attribute to appear. It is always created on real AWS.
resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  count     = var.emulator_endpoint == null ? 1 : 0
  queue_url = aws_sqs_queue.dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.reports.arn]
  })
}

# Deny any non-TLS access to either queue.
data "aws_iam_policy_document" "tls_only" {
  for_each = { reports = aws_sqs_queue.reports.arn, dlq = aws_sqs_queue.dlq.arn }
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["sqs:*"]
    resources = [each.value]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "tls_only" {
  for_each  = { reports = aws_sqs_queue.reports.id, dlq = aws_sqs_queue.dlq.id }
  queue_url = each.value
  policy    = data.aws_iam_policy_document.tls_only[each.key].json
}
