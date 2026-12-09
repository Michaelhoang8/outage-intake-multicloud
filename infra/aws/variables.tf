variable "region" {
  description = "AWS region. ca-central-1 keeps data in Canada."
  type        = string
  default     = "ca-central-1"
}

variable "environment" {
  description = "Environment name, used in resource names."
  type        = string
  default     = "dev"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,15}$", var.environment))
    error_message = "environment must be 2-16 lowercase letters, digits or hyphens."
  }
}

variable "eks_oidc_provider_arn" {
  description = "ARN of the EKS cluster's IAM OIDC provider (for IAM Roles for Service Accounts)."
  type        = string
}

variable "eks_oidc_issuer" {
  description = "EKS OIDC issuer host and path without https://, e.g. oidc.eks.ca-central-1.amazonaws.com/id/EXAMPLE."
  type        = string
  validation {
    condition     = !startswith(var.eks_oidc_issuer, "https://")
    error_message = "Pass the issuer without the https:// prefix."
  }
}

variable "k8s_namespace" {
  description = "Kubernetes namespace the workloads run in (must match deploy/k8s/overlays/aws)."
  type        = string
  default     = "outage"
}

variable "max_receive_count" {
  description = "Deliveries before a message moves to the dead-letter queue."
  type        = number
  default     = 5
}

variable "visibility_timeout_seconds" {
  description = "How long a received message stays hidden while the worker processes it."
  type        = number
  default     = 60
}

variable "oldest_message_alarm_seconds" {
  description = "Alarm when the oldest message in the main queue is older than this."
  type        = number
  default     = 300
}

variable "alarm_email" {
  description = "Optional e-mail address subscribed to the alarm topic."
  type        = string
  default     = null
}

variable "emulator_endpoint" {
  description = "Local AWS emulator URL for testing only (e.g. http://127.0.0.1:5000). Leave null for real AWS."
  type        = string
  default     = null
}
