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

  default = []

  validation {
    condition     = !contains(var.ips_permitidos, "0.0.0.0/0")
    error_message = "0.0.0.0/0 expõe Consul e RabbitMQ sem autenticação à internet. Prefira a lista VAZIA e o túnel SSM."
  }

  # A exigência de "ao menos um IP" foi REMOVIDA, e a lista vazia passou a ser
  # o padrão recomendado. Antes, não informar IP significava não conseguir
  # inspecionar o sistema; hoje significa inspecionar pelo túnel SSM, que não
  # precisa de porta aberta nenhuma.
}

variable "portas_inspecao" {
  description = <<-FIM
    Portas abertas para `ips_permitidos`. VAZIA por padrão, e isto é a decisão
    de segurança mais importante deste módulo.

    O Consul não tem autenticação neste projeto e a interface do RabbitMQ usa
    credencial de desenvolvimento. Abrir 8500, 15672 e 8080 para a internet —
    mesmo restrito a uma lista de IPs — significa que um endereço comprometido,
    ou uma lista desatualizada, dá leitura e ESCRITA no estado das tarefas, nos
    checkpoints e no lock de liderança.

    O acesso agora é por túnel do SSM, que já era documentado como alternativa:

      aws ssm start-session --target <id> \
        --document-name AWS-StartPortForwardingSession \
        --parameters '{"portNumber":["8080"],"localPortNumber":["8080"]}'

    O túnel autentica pelo IAM, trafega cifrado e não precisa de porta aberta.
    Fechar estas portas resolveu, de uma vez: serviço sem autenticação exposto,
    senha fraca do RabbitMQ alcançável de fora, o IP de casa de cada integrante
    virando segredo necessário, e esse mesmo IP aparecendo no plano do Terraform
    que o CI comenta em pull request de repositório público.

    Para reabrir (não recomendado): defina esta lista e `ips_permitidos`.
  FIM
  type        = list(number)
  default     = []
}
