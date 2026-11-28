variable "regiao" {
  type    = string
  default = "us-east-1"
}

variable "ips_permitidos" {
  description = "Um /32 por integrante do grupo. Descubra o seu com: curl -s ifconfig.me"
  type        = list(string)
}

variable "email_alerta" {
  description = "Para onde os alertas de orçamento vão"
  type        = string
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
