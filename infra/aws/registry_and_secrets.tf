resource "aws_ecr_repository" "app" {
  name                 = "${local.name}/outage-intake"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "KMS"
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the 20 most recent images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 20 }
      action       = { type = "expire" }
    }]
  })
}

# Database credentials live in Secrets Manager. The database itself (e.g. RDS PostgreSQL) is out of
# scope for this module; scripts/sync-secret-aws.sh builds the Kubernetes Secret from this entry.
resource "random_password" "db" {
  length  = 32
  special = false
}

resource "aws_secretsmanager_secret" "db" {
  name                    = "${local.name}/database"
  description             = "PostgreSQL credentials for outage-intake (${var.environment})"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "db" {
  secret_id = aws_secretsmanager_secret.db.id
  secret_string = jsonencode({
    username = "outage"
    password = random_password.db.result
    dbname   = "outage"
  })
  lifecycle {
    # After the first apply, rotate the password in Secrets Manager rather than through Terraform.
    ignore_changes = [secret_string]
  }
}
