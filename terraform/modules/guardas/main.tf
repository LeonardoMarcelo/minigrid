# ---------------------------------------------------------------------------
# GUARDAS DE ORÇAMENTO
# ---------------------------------------------------------------------------
# Este módulo existe porque o anti-objetivo número um do projeto é "instância
# ligada esquecida consumindo o crédito até o fim". Ele é aplicado ANTES do
# módulo de computação, de propósito: o alarme tem de estar armado antes de
# existir algo que gaste.
#
# AWS Budgets é gratuito para os dois primeiros orçamentos, então a guarda em
# si não consome o que protege.
#
# Três limiares em vez de um: 20% avisa que o relógio começou, 50% é hora de
# conferir o que está ligado, e 80% é urgência. Um alarme único em 80% chegaria
# tarde demais para mudar o comportamento.
# ---------------------------------------------------------------------------

resource "aws_budgets_budget" "credito" {
  name         = "${var.prefixo}-credito"
  budget_type  = "COST"
  limit_amount = var.teto_dolares
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = var.limiares_percentuais
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.email_alerta]
    }
  }

  # Também sobre a PREVISÃO, não só sobre o gasto realizado. O Cost Explorer
  # atrasa até 24h; a previsão avisa que o ritmo atual estoura o teto antes de
  # ele estourar, que é quando ainda dá para desligar algo.
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.email_alerta]
  }
}
