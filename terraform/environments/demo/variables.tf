variable "regiao" {
  type    = string
  default = "us-east-1"
}

variable "ips_permitidos" {
  description = <<-FIM
    IPs com acesso DIRETO às interfaces de inspeção. Deixe VAZIA.

    O acesso ao painel, ao Consul e ao RabbitMQ é por túnel do SSM, que
    autentica pelo IAM e não exige porta aberta. Ver `portas_inspecao` no
    módulo de rede para o porquê — resumidamente, o Consul não tem
    autenticação, e um IP na lista é tudo o que separa um estranho do estado
    das tarefas.

    Consequência boa: nenhum IP de casa precisa virar segredo do GitHub, e
    nenhum aparece no plano que o CI comenta em pull request público.
  FIM
  type        = list(string)
  default     = []
}

variable "email_alerta" {
  description = "Para onde os alertas de orçamento vão"
  type        = string
  # `sensitive` porque o workflow Infraestrutura comenta o plano inteiro no
  # pull request, e este repositório é público: sem isto, o endereço apareceria
  # em `subscriber_email_addresses` dentro do comentário. Com isto, o plano
  # mostra "(sensitive value)". O mascaramento de segredo do GitHub não
  # cobriria esse caso — ele filtra o log do job, e o comentário é escrito pela
  # API a partir de um arquivo em disco.
  sensitive = true
}

variable "teto_dolares" {
  description = "Crédito total. Alertas em 20%, 50% e 80% dele."
  type        = string
  default     = "50"
}

variable "repositorio_git" {
  description = "Repositório público que o user-data clona nas instâncias"
  type        = string
  default     = "https://github.com/LeonardoMarcelo/minigrid.git"
}

variable "criar_instancias" {
  description = <<-FIM
    Interruptor de custo, e a razão pela qual ele existe:

    `false` cria apenas o que é GRATUITO — VPC, security group, repositórios
    ECR vazios e o orçamento com alertas. Dá para validar a infraestrutura
    inteira, conferir o plano e armar as guardas sem gastar um centavo.

    `true` acende as duas EC2, e aí o relógio começa: US$ 0,068 por hora com
    as duas ligadas. Ligue, demonstre, e desligue com ./scripts/desligar.sh
  FIM
  type        = bool
  default     = false
}

variable "chave_publica_ssh" {
  description = "Deixe vazio. O acesso é por SSM Session Manager, sem porta 22 e sem par de chaves."
  type        = string
  default     = ""
}
