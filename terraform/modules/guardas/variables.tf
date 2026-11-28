variable "prefixo" {
  type    = string
  default = "minigrid"
}

variable "teto_dolares" {
  description = "Crédito total disponível. O projeto projeta usar 10 a 12 dos 50."
  type        = string
  default     = "50"
}

variable "limiares_percentuais" {
  description = "20% = o relógio começou; 50% = confira o que está ligado; 80% = urgência"
  type        = list(number)
  default     = [20, 50, 80]
}

variable "email_alerta" {
  description = "Para onde o alerta vai. Sem isto a guarda não guarda nada."
  type        = string
  # Precisa ser `sensitive` aqui também: a marcação não se propaga do ambiente
  # para o módulo, e é dentro do módulo que o endereço entra no recurso que o
  # plano imprime.
  sensitive = true
}
