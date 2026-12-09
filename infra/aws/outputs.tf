output "sqs_queue_url" {
  value = aws_sqs_queue.reports.url
}

output "sqs_dlq_url" {
  value = aws_sqs_queue.dlq.url
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "relay_role_arn" {
  value = aws_iam_role.workload["relay"].arn
}

output "worker_role_arn" {
  value = aws_iam_role.workload["worker"].arn
}

output "db_secret_arn" {
  value = aws_secretsmanager_secret.db.arn
}

output "alarm_topic_arn" {
  value = aws_sns_topic.alarms.arn
}
