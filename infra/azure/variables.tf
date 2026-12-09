variable "subscription_id" {
  description = "Azure subscription to deploy into."
  type        = string
}

variable "location" {
  description = "Azure region. canadacentral keeps data in Canada."
  type        = string
  default     = "canadacentral"
}

variable "environment" {
  description = "Environment name, used in resource names."
  type        = string
  default     = "dev"
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,9}$", var.environment))
    error_message = "environment must be 2-10 lowercase letters or digits (it is used in globally unique names)."
  }
}

variable "aks_oidc_issuer_url" {
  description = "OIDC issuer URL of the AKS cluster (az aks show --query oidcIssuerProfile.issuerUrl)."
  type        = string
  validation {
    condition     = startswith(var.aks_oidc_issuer_url, "https://")
    error_message = "aks_oidc_issuer_url must start with https://."
  }
}

variable "k8s_namespace" {
  description = "Kubernetes namespace the workloads run in (must match deploy/k8s/overlays/azure)."
  type        = string
  default     = "outage"
}

variable "max_delivery_count" {
  description = "Deliveries before Service Bus dead-letters a message."
  type        = number
  default     = 5
}

variable "alert_email" {
  description = "Optional e-mail address for the action group."
  type        = string
  default     = null
}

variable "key_vault_allowed_ips" {
  description = "Public IPs/CIDRs allowed to reach Key Vault (the machine running Terraform and the secret sync)."
  type        = list(string)
  default     = []
}
