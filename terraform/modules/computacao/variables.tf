variable "prefixo" {
  type    = string
  default = "minigrid"
}
variable "criar" {
  description = "false = nada cobrado por hora. Ver a variável homônima no ambiente."
  type        = bool
  default     = false
}
variable "id_subnet" { type = string }
variable "id_grupo_seguranca" { type = string }
variable "registro_ecr" { type = string }
variable "repositorio_git" { type = string }
variable "regiao" {
  type    = string
  default = "us-east-1"
}

variable "tipo_nucleo" {
  description = "2 vCPU e 4 GB: cabe Consul, RabbitMQ, armazém, 2 coordenadores, trabalhador e painel (~1,1 GB)"
  type        = string
  default     = "t3.medium"
}

variable "tipo_graviton" {
  description = "ARM nativo, e mais barato que o x86 equivalente: US$ 0,0168/h contra US$ 0,0416/h"
  type        = string
  default     = "t4g.small"
}

variable "disco_gb" {
  description = "Cobrado mesmo com a instância desligada. 20 GB x 2 = US$ 3,20/mês."
  type        = number
  default     = 20
}
