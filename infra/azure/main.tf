data "azurerm_client_config" "current" {}

resource "random_string" "suffix" {
  length  = 5
  upper   = false
  special = false
}

locals {
  name   = "outage-${var.environment}"
  unique = "outage${var.environment}${random_string.suffix.result}" # for globally unique names
  tags = {
    project     = "outage-intake"
    environment = var.environment
    managed_by  = "terraform"
  }
  workloads = {
    relay  = { service_account = "outage-relay", role = "Azure Service Bus Data Sender" }
    worker = { service_account = "outage-worker", role = "Azure Service Bus Data Receiver" }
  }
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${local.name}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.tags
}
