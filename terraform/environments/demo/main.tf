# ---------------------------------------------------------------------------
# AMBIENTE DE DEMONSTRAÇÃO DO MINIGRID
# ---------------------------------------------------------------------------
# A ORDEM dos módulos aqui é uma decisão, não acidente:
#
#   guardas    PRIMEIRO. O orçamento com alertas tem de estar armado antes de
#              existir algo que gaste. Armar depois é armar tarde.
#   rede       VPC, subnet pública e security group. Sem NAT Gateway: ver o
#              comentário no módulo, que explica por que US$ 32/mês é
#              inaceitável num projeto de US$ 50.
#   registro   repositórios ECR, vazios e gratuitos.
#   computacao as duas EC2. É o ÚNICO módulo que cobra por hora, e ele está
#              atrás do interruptor `criar_instancias`.
# ---------------------------------------------------------------------------

module "guardas" {
  source = "../../modules/guardas"

  teto_dolares = var.teto_dolares
  email_alerta = var.email_alerta
}

module "rede" {
  source = "../../modules/rede"

  ips_permitidos = var.ips_permitidos
  zona           = "${var.regiao}a"
}

module "registro" {
  source = "../../modules/registro"
}

module "computacao" {
  source = "../../modules/computacao"

  criar              = var.criar_instancias
  id_subnet          = module.rede.id_subnet_publica
  id_grupo_seguranca = module.rede.id_grupo_seguranca
  registro_ecr       = module.registro.registro
  repositorio_git    = var.repositorio_git
  regiao             = var.regiao

  # As instâncias leem e escrevem no Parameter Store para compartilhar a
  # credencial do armazém. A política mínima para isso é acrescentada aqui,
  # fora das duas políticas gerenciadas do módulo.
  depends_on = [module.rede, module.registro]
}

# ---------------------------------------------------------------------------
# Permissão extra das instâncias: o Parameter Store
# ---------------------------------------------------------------------------
# A EC2-A grava a credencial do armazém e a EC2-B a lê. Alternativa seria o
# Terraform gerar o segredo e passá-lo por user-data — mas então ele ficaria
# no state, que é exatamente o que se quer evitar.
#
# Escopo restrito ao prefixo /minigrid/: a instância não pode ler parâmetro de
# mais ninguém na conta.
# ---------------------------------------------------------------------------
data "aws_caller_identity" "atual" {}

resource "aws_iam_role_policy" "parametros" {
  name = "minigrid-parametros"
  role = module.computacao.nome_role

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ssm:GetParameter",
        "ssm:PutParameter",
      ]
      Resource = "arn:aws:ssm:${var.regiao}:${data.aws_caller_identity.atual.account_id}:parameter/minigrid/*"
    }]
  })
}
