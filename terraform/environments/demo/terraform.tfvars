# ---------------------------------------------------------------------------
# CONFIGURAÇÃO DO AMBIENTE DE DEMONSTRAÇÃO
# ---------------------------------------------------------------------------
# Nada sensível aqui. Segredo vai para os secrets do GitHub ou o Parameter
# Store — este arquivo é versionado em repositório PÚBLICO.
# ---------------------------------------------------------------------------

regiao = "us-east-1"

# Um /32 por integrante do grupo. Descubra o seu com:
#   curl -s ifconfig.me
#
# NÃO use 0.0.0.0/0: há validação no módulo que recusa, porque as interfaces
# do Consul e do RabbitMQ não têm autenticação neste projeto.
ips_permitidos = [
  # "SEU.IP.AQUI/32",
]

# Para onde os alertas de orçamento vão. NÃO versionado com valor real: este
# repositório é público, e endereço de e-mail em repositório público vira alvo
# de varredura automatizada.
#
# Informe o seu de um destes jeitos:
#   terraform apply -var="email_alerta=voce@exemplo.com"
#   export TF_VAR_email_alerta="voce@exemplo.com"
#   ou descomente a linha abaixo em uma cópia local (o .gitignore não a cobre,
#   então prefira as duas opções acima)
#
# email_alerta = "voce@exemplo.com"

teto_dolares = "50"

# ---------------------------------------------------------------------------
# O INTERRUPTOR DE CUSTO
# ---------------------------------------------------------------------------
# `false` cria só o que é gratuito: VPC, security group, ECR vazio e o
# orçamento com alertas. Dá para validar tudo e armar as guardas sem gastar.
#
# `true` acende as duas EC2, e o relógio começa: US$ 0,068/h. Ligue para
# demonstrar e desligue com ./scripts/desligar.sh
# ---------------------------------------------------------------------------
criar_instancias = false
