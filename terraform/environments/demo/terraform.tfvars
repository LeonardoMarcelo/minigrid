# ---------------------------------------------------------------------------
# CONFIGURAÇÃO DO AMBIENTE DE DEMONSTRAÇÃO
# ---------------------------------------------------------------------------
# Nada sensível aqui. Segredo vai para os secrets do GitHub ou o Parameter
# Store — este arquivo é versionado em repositório PÚBLICO.
# ---------------------------------------------------------------------------

regiao = "us-east-1"

# Fica VAZIA aqui, e é de propósito: esta lista é o que o security group
# libera, e cada entrada é o IP de casa de alguém — dado pessoal, em um
# repositório público, apontando para um Consul e um RabbitMQ sem senha.
#
# O seu IP vai em `local.auto.tfvars`, que o .gitignore cobre e o Terraform
# carrega sozinho (qualquer `*.auto.tfvars` sobrepõe o que está aqui):
#
#   echo "ips_permitidos = [\"$(curl -s ifconfig.me)/32\"]" > local.auto.tfvars
#
# NÃO use 0.0.0.0/0: há validação no módulo que recusa.
ips_permitidos = []

# Para onde os alertas de orçamento vão. Sem valor aqui pelo mesmo motivo:
# endereço de e-mail em repositório público vira alvo de varredura.
#
# Local, junto do IP, no mesmo local.auto.tfvars:
#   email_alerta = "voce@exemplo.com"
#
# No CI, pelo segredo EMAIL_ALERTA do GitHub (ver "Passo a passo" no README).
# A variável é declarada `sensitive`, então o plano que o workflow comenta no
# PR mostra "(sensitive value)" em vez do endereço.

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
