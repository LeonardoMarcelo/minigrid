# ---------------------------------------------------------------------------
# CONFIGURAÇÃO DO AMBIENTE DE DEMONSTRAÇÃO
# ---------------------------------------------------------------------------
# Nada sensível aqui. Segredo vai para os secrets do GitHub ou o Parameter
# Store — este arquivo é versionado em repositório PÚBLICO.
# ---------------------------------------------------------------------------

regiao = "us-east-1"

# Fica VAZIA, e agora isso é o padrão RECOMENDADO, não um placeholder.
#
# O acesso ao painel, ao Consul e ao RabbitMQ é por túnel do SSM:
#
#   aws ssm start-session --target <id-da-instancia> \
#     --document-name AWS-StartPortForwardingSession \
#     --parameters '{"portNumber":["8080"],"localPortNumber":["8080"]}'
#
# E então http://localhost:8080 no navegador.
#
# O túnel autentica pelo IAM e não precisa de porta aberta. Com a lista vazia,
# o security group não libera NADA para a internet — e o Consul, que não tem
# autenticação neste projeto, deixa de ser alcançável de fora da VPC.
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
