resource "azurerm_servicebus_namespace" "main" {
  name                = "sb-${local.unique}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "Standard"
  local_auth_enabled  = false # Entra ID (workload identity) only; no SAS keys or connection strings
  minimum_tls_version = "1.2"
  tags                = local.tags
}

resource "azurerm_servicebus_queue" "reports" {
  name                                 = "outage-reports"
  namespace_id                         = azurerm_servicebus_namespace.main.id
  max_delivery_count                   = var.max_delivery_count
  lock_duration                        = "PT1M"
  default_message_ttl                  = "P4D"
  dead_lettering_on_message_expiration = true
}

# One user-assigned identity per workload, federated to its Kubernetes service account.
resource "azurerm_user_assigned_identity" "workload" {
  for_each            = local.workloads
  name                = "id-${local.name}-${each.key}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.tags
}

resource "azurerm_federated_identity_credential" "workload" {
  for_each                  = local.workloads
  name                      = "aks-${each.value.service_account}"
  user_assigned_identity_id = azurerm_user_assigned_identity.workload[each.key].id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = var.aks_oidc_issuer_url
  subject                   = "system:serviceaccount:${var.k8s_namespace}:${each.value.service_account}"
}

# Sender or Receiver only, scoped to the one queue (not the namespace).
resource "azurerm_role_assignment" "queue" {
  for_each             = local.workloads
  scope                = azurerm_servicebus_queue.reports.id
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.workload[each.key].principal_id
  principal_type       = "ServicePrincipal"
}
