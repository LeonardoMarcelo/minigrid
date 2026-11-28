output "nome_orcamento" { value = aws_budgets_budget.credito.name }
output "alertas_em_dolares" {
  description = "Os valores em que o e-mail chega, para o README poder citá-los"
  value = [
    for p in var.limiares_percentuais :
    format("%.2f", tonumber(var.teto_dolares) * p / 100)
  ]
}
