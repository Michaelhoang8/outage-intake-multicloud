terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.0, < 7.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6, < 4.0"
    }
  }
}

provider "aws" {
  region = var.region

  # Only set for local verification against an AWS API emulator (moto); null in real use.
  skip_credentials_validation = var.emulator_endpoint != null
  skip_requesting_account_id  = var.emulator_endpoint != null
  skip_metadata_api_check     = var.emulator_endpoint != null

  endpoints {
    sqs            = var.emulator_endpoint
    iam            = var.emulator_endpoint
    sts            = var.emulator_endpoint
    ecr            = var.emulator_endpoint
    secretsmanager = var.emulator_endpoint
    cloudwatch     = var.emulator_endpoint
    sns            = var.emulator_endpoint
    kms            = var.emulator_endpoint
  }

  default_tags {
    tags = {
      project     = "outage-intake"
      environment = var.environment
      managed_by  = "terraform"
    }
  }
}
