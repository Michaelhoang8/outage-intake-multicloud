output "servicebus_fqdn" {
  value = "${azurerm_servicebus_namespace.main.name}.servicebus.windows.net"
}

output "acr_login_server" {
  value = azurerm_container_registry.main.login_server
}

output "relay_client_id" {
  value = azurerm_user_assigned_identity.workload["relay"].client_id
}

output "worker_client_id" {
  value = azurerm_user_assigned_identity.workload["worker"].client_id
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "resource_group" {
  value = azurerm_resource_group.main.name
}
