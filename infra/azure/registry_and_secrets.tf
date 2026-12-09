resource "azurerm_container_registry" "main" {
  name                = "acr${local.unique}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "Standard"
  admin_enabled       = false
  tags                = local.tags
}

resource "azurerm_key_vault" "main" {
  name                       = "kv-${local.unique}"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  purge_protection_enabled   = true
  soft_delete_retention_days = 7
  tags                       = local.tags

  # Deny by default. Terraform writes the database secret from outside Azure, so the
  # deployer's public IP (or CI runner range) must be listed in key_vault_allowed_ips.
  network_acls {
    default_action = "Deny"
    bypass         = "AzureServices"
    ip_rules       = var.key_vault_allowed_ips
  }
}

# The identity running Terraform needs to write the generated secret.
resource "azurerm_role_assignment" "deployer_secrets" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "random_password" "db" {
  length  = 32
  special = false
}

# Database credentials. The database itself (e.g. Azure Database for PostgreSQL) is out of scope;
# scripts/sync-secret-azure.sh builds the Kubernetes Secret from this entry.
resource "azurerm_key_vault_secret" "db_password" {
  name            = "database-password"
  value           = random_password.db.result
  key_vault_id    = azurerm_key_vault.main.id
  content_type    = "text/plain"
  expiration_date = timeadd(plantimestamp(), "8760h")
  depends_on      = [azurerm_role_assignment.deployer_secrets]
  lifecycle {
    ignore_changes = [value, expiration_date]
  }
}
