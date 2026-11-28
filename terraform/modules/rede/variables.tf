variable "prefixo" {
  description = "Prefixo de nome dos recursos"
  type        = string
  default     = "minigrid"
}

variable "cidr_vpc" {
  type    = string
  default = "10.0.0.0/16"
}

variable "cidr_subnet" {
  type    = string
  default = "10.0.1.0/24"
}

variable "zona" {
  description = "Zona de disponibilidade. Uma só: o requisito não pede alta disponibilidade de infraestrutura, e cada zona extra multiplica o custo de rede."
  type        = string
  default     = "us-east-1a"
}

variable "ips_permitidos" {
  description = <<-FIM
    CIDRs que podem alcançar as interfaces de inspeção — um /32 por integrante
    do grupo. Acrescentar um colega é uma linha no terraform.tfvars.

    NÃO use 0.0.0.0/0: as interfaces do Consul e do RabbitMQ não têm
    autenticação configurada neste projeto.
  FIM
  type        = list(string)

  validation {
    condition     = !contains(var.ips_permitidos, "0.0.0.0/0")
    error_message = "0.0.0.0/0 expõe Consul e RabbitMQ sem autenticação à internet. Use o seu IP: curl -s ifconfig.me"
  }

  validation {
    condition     = length(var.ips_permitidos) > 0
    error_message = "Informe ao menos um IP, senão ninguém consegue inspecionar o sistema."
  }
}

variable "portas_inspecao" {
  description = "Consul (8500), RabbitMQ (15672) e painel (8080)"
  type        = list(number)
  default     = [8500, 15672, 8080]
}
