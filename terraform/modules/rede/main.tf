# ---------------------------------------------------------------------------
# REDE — e o que NÃO há nela
# ---------------------------------------------------------------------------
# A decisão mais importante deste módulo é uma ausência: NÃO EXISTE NAT
# GATEWAY. Um NAT Gateway custa cerca de US$ 32 por mês cada, e o orçamento
# deste projeto é de US$ 50 no total. Três deles — o padrão de uma rede
# "correta" com uma zona por AZ — consumiriam o crédito inteiro antes da
# entrega.
#
# A alternativa adotada: subnet pública, instâncias com IP público e Security
# Group fechado. As instâncias precisam de saída para a internet (puxar
# imagem do ECR, pacotes do dnf) e isso é tudo. Entrada é controlada por
# regra, não por topologia.
#
# A troca é consciente e vai declarada no relatório: em produção de verdade os
# trabalhadores ficariam em subnet privada atrás de NAT, e o custo seria
# justificável. Aqui o crédito é o recurso escasso.
# ---------------------------------------------------------------------------

resource "aws_vpc" "esta" {
  cidr_block           = var.cidr_vpc
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${var.prefixo}-vpc" }
}

resource "aws_internet_gateway" "este" {
  vpc_id = aws_vpc.esta.id
  tags   = { Name = "${var.prefixo}-igw" }
}

resource "aws_subnet" "publica" {
  vpc_id                  = aws_vpc.esta.id
  cidr_block              = var.cidr_subnet
  availability_zone       = var.zona
  map_public_ip_on_launch = true

  tags = { Name = "${var.prefixo}-subnet-publica" }
}

resource "aws_route_table" "publica" {
  vpc_id = aws_vpc.esta.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.este.id
  }

  tags = { Name = "${var.prefixo}-rt-publica" }
}

resource "aws_route_table_association" "publica" {
  subnet_id      = aws_subnet.publica.id
  route_table_id = aws_route_table.publica.id
}

# ---------------------------------------------------------------------------
# SECURITY GROUP
# ---------------------------------------------------------------------------
# Três regras, e cada uma responde a uma pergunta diferente:
#
# 1. Quem pode INSPECIONAR o sistema (Consul, RabbitMQ, painel)? Uma lista de
#    endereços, um por integrante do grupo. Nunca 0.0.0.0/0 — as interfaces do
#    Consul e do RabbitMQ não têm autenticação configurada neste projeto, e
#    expô-las à internet seria entregar o sistema.
#
# 2. Como as duas instâncias conversam? Por AUTO-REFERÊNCIA ao próprio grupo.
#    É o que permite o trabalhador na EC2-B alcançar o RabbitMQ na EC2-A sem
#    ninguém escrever endereço em regra nenhuma.
#
# 3. A porta 22 está aberta? NÃO. O acesso administrativo é por AWS SSM
#    Session Manager, que não exige porta de entrada nem par de chaves. Chave
#    SSH é a credencial de longa duração que mais vaza em trabalho acadêmico.
# ---------------------------------------------------------------------------

resource "aws_security_group" "minigrid" {
  name = "${var.prefixo}-sg"
  # SEM ACENTO, e nao e preferencia de estilo: a API da EC2 recusa
  # descricao de security group com caractere fora de ASCII
  # ("Character sets beyond ASCII are not supported"). O `terraform validate`
  # nao pega isso — e um limite da API, nao da sintaxe. Descoberto no primeiro
  # apply real.
  description = "MiniGrid: sem porta aberta para a internet, trafego interno livre, sem SSH"
  vpc_id      = aws_vpc.esta.id

  tags = { Name = "${var.prefixo}-sg" }
}

resource "aws_vpc_security_group_ingress_rule" "inspecao" {
  # Produto cartesiano de porta por IP permitido: cada integrante do grupo
  # ganha acesso às três interfaces de inspeção, e a ninguém mais.
  for_each = {
    for par in setproduct(var.portas_inspecao, var.ips_permitidos) :
    "${par[0]}-${replace(par[1], "/", "_")}" => { porta = par[0], cidr = par[1] }
  }

  security_group_id = aws_security_group.minigrid.id
  description       = "inspecao na porta ${each.value.porta} a partir de ${each.value.cidr}"
  cidr_ipv4         = each.value.cidr
  from_port         = each.value.porta
  to_port           = each.value.porta
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "interno" {
  security_group_id            = aws_security_group.minigrid.id
  description                  = "trafego entre as instancias do MiniGrid"
  referenced_security_group_id = aws_security_group.minigrid.id
  ip_protocol                  = "-1"
}

resource "aws_vpc_security_group_egress_rule" "saida" {
  security_group_id = aws_security_group.minigrid.id
  description       = "saida para ECR, repositorios de pacote e API do SSM"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
