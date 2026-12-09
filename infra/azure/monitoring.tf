resource "azurerm_monitor_action_group" "oncall" {
  name                = "ag-${local.name}"
  resource_group_name = azurerm_resource_group.main.name
  short_name          = "outage"
  tags                = local.tags

  dynamic "email_receiver" {
    for_each = var.alert_email == null ? [] : [var.alert_email]
    content {
      name          = "oncall"
      email_address = email_receiver.value
    }
  }
}

# Any dead-lettered message needs a human: see docs/RUNBOOK.md "Messages in the dead-letter queue".
resource "azurerm_monitor_metric_alert" "dead_letters" {
  name                = "alert-${local.name}-dead-letters"
  resource_group_name = azurerm_resource_group.main.name
  scopes              = [azurerm_servicebus_namespace.main.id]
  description         = "Outage reports are being dead-lettered. Runbook: docs/RUNBOOK.md#dead-letter"
  severity            = 2
  frequency           = "PT1M"
  window_size         = "PT5M"
  tags                = local.tags

  criteria {
    metric_namespace = "Microsoft.ServiceBus/namespaces"
    metric_name      = "DeadletteredMessages"
    aggregation      = "Maximum"
    operator         = "GreaterThan"
    threshold        = 0
    dimension {
      name     = "EntityName"
      operator = "Include"
      values   = [azurerm_servicebus_queue.reports.name]
    }
  }

  action {
    action_group_id = azurerm_monitor_action_group.oncall.id
  }
}

# Workers are down or too slow: see docs/RUNBOOK.md "Queue backlog".
resource "azurerm_monitor_metric_alert" "backlog" {
  name                = "alert-${local.name}-backlog"
  resource_group_name = azurerm_resource_group.main.name
  scopes              = [azurerm_servicebus_namespace.main.id]
  description         = "Outage report backlog is growing. Runbook: docs/RUNBOOK.md#backlog"
  severity            = 2
  frequency           = "PT1M"
  window_size         = "PT5M"
  tags                = local.tags

  criteria {
    metric_namespace = "Microsoft.ServiceBus/namespaces"
    metric_name      = "ActiveMessages"
    aggregation      = "Minimum"
    operator         = "GreaterThan"
    threshold        = 100
    dimension {
      name     = "EntityName"
      operator = "Include"
      values   = [azurerm_servicebus_queue.reports.name]
    }
  }

  action {
    action_group_id = azurerm_monitor_action_group.oncall.id
  }
}

resource "azurerm_monitor_diagnostic_setting" "servicebus" {
  name                       = "to-log-analytics"
  target_resource_id         = azurerm_servicebus_namespace.main.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id

  enabled_log {
    category_group = "allLogs"
  }
  enabled_metric {
    category = "AllMetrics"
  }
}
