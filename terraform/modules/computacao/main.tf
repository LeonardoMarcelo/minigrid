# ---------------------------------------------------------------------------
# AS DUAS INSTÂNCIAS — a heterogeneidade do requisito D
# ---------------------------------------------------------------------------
# Este módulo é a resposta ao pedido do enunciado: "ao menos um trabalhador
# deve rodar em uma arquitetura de processador diferente da dos demais, por
# exemplo ARM emulado".
#
# Não há emulação aqui. A EC2-A é x86_64 e a EC2-B é Graviton, aarch64 nativo.
# E o Graviton é MAIS BARATO por hora que o x86 equivalente: US$ 0,0168 contra
# US$ 0,0416. A heterogeneidade real saiu mais barata que a emulada.
#
# AMI resolvida por PARÂMETRO DO SSM, nunca por ID fixo: ID de AMI varia por
# região e envelhece — um ID escrito no código hoje falha o `apply` em alguns
# meses, com erro que não diz o motivo.
# ---------------------------------------------------------------------------

data "aws_ssm_parameter" "ami_x86" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_ssm_parameter" "ami_arm" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

# ---------------------------------------------------------------------------
# PERMISSÕES DA INSTÂNCIA
# ---------------------------------------------------------------------------
# Duas políticas gerenciadas, e nada mais:
#
#   SSM           é como se entra na máquina. Sem isto seria preciso porta 22
#                 aberta e um par de chaves — a credencial de longa duração que
#                 mais vaza em trabalho acadêmico.
#   ECR somente   a instância PUXA imagem, nunca publica. Quem publica é o CI,
#   leitura       com credencial de curta duração via OIDC.
# ---------------------------------------------------------------------------

resource "aws_iam_role" "instancia" {
  name = "${var.prefixo}-instancia"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.instancia.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy_attachment" "ecr_leitura" {
  role       = aws_iam_role.instancia.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

resource "aws_iam_instance_profile" "instancia" {
  name = "${var.prefixo}-instancia"
  role = aws_iam_role.instancia.name
}

# ---------------------------------------------------------------------------
# EC2-A — x86_64, o núcleo do sistema
# ---------------------------------------------------------------------------
resource "aws_instance" "nucleo" {
  count = var.criar ? 1 : 0

  ami                         = data.aws_ssm_parameter.ami_x86.value
  instance_type               = var.tipo_nucleo
  subnet_id                   = var.id_subnet
  vpc_security_group_ids      = [var.id_grupo_seguranca]
  iam_instance_profile        = aws_iam_instance_profile.instancia.name
  associate_public_ip_address = true

  # IMDSv2 obrigatório: a versão 1 permite a qualquer processo no host obter
  # as credenciais da instância com uma requisição HTTP simples, e aqui há um
  # contêiner executando código recebido pela rede.
  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_size = var.disco_gb
    volume_type = "gp3"
    encrypted   = true
    # O disco é cobrado mesmo com a instância DESLIGADA (~US$ 0,08/GB-mês).
    # 20 GB x 2 instâncias = US$ 3,20/mês de custo que não para.
    delete_on_termination = true
  }

  user_data_replace_on_change = true
  user_data = templatefile("${path.module}/templates/user-data-nucleo.sh.tftpl", {
    repositorio = var.repositorio_git
    registro    = var.registro_ecr
    regiao      = var.regiao
  })

  tags = {
    Name        = "${var.prefixo}-nucleo"
    Papel       = "nucleo"
    Arquitetura = "x86_64"
  }
}

# ---------------------------------------------------------------------------
# EC2-B — aarch64 (Graviton), o nó de arquitetura diferente
# ---------------------------------------------------------------------------
resource "aws_instance" "graviton" {
  count = var.criar ? 1 : 0

  ami                         = data.aws_ssm_parameter.ami_arm.value
  instance_type               = var.tipo_graviton
  subnet_id                   = var.id_subnet
  vpc_security_group_ids      = [var.id_grupo_seguranca]
  iam_instance_profile        = aws_iam_instance_profile.instancia.name
  associate_public_ip_address = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_size           = var.disco_gb
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  user_data_replace_on_change = true
  user_data = templatefile("${path.module}/templates/user-data-graviton.sh.tftpl", {
    repositorio = var.repositorio_git
    registro    = var.registro_ecr
    regiao      = var.regiao
    # O ÚNICO acoplamento entre as duas instâncias, e ele vem de output do
    # Terraform — não de valor digitado à mão em arquivo de configuração.
    ip_nucleo = aws_instance.nucleo[0].private_ip
  })

  # Ordem explícita: o núcleo precisa existir para o IP privado dele ser
  # conhecido. O `depends_on` torna isso visível em vez de implícito na
  # referência acima.
  depends_on = [aws_instance.nucleo]

  tags = {
    Name        = "${var.prefixo}-graviton"
    Papel       = "trabalhador-arm"
    Arquitetura = "aarch64"
  }
}
