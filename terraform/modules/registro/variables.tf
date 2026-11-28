variable "prefixo" {
  type    = string
  default = "minigrid"
}

variable "imagens" {
  description = "Uma por Dockerfile. `base` serve coordenador, painel e cliente."
  type        = list(string)
  default     = ["base", "trabalhador"]
}
