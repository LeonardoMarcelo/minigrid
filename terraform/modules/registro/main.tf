# ---------------------------------------------------------------------------
# REGISTRO DE IMAGENS (ECR)
# ---------------------------------------------------------------------------
# Duas imagens, construídas uma vez no CI para linux/amd64 E linux/arm64, e
# puxadas pelos dois hosts. É este registro que torna o requisito D prático:
# sem ele, a EC2 Graviton teria de construir a própria imagem, e um build de
# `grpcio` em t4g.small levaria mais tempo que a aula inteira.
#
# A política de ciclo de vida não é zelo estético: cada tag é uma cópia da
# imagem, e o ECR cobra por GB armazenado. Guardar as 10 últimas é o bastante
# para voltar atrás, e o resto é consumo de crédito sem uso.
# ---------------------------------------------------------------------------

resource "aws_ecr_repository" "imagem" {
  for_each = toset(var.imagens)

  name                 = "${var.prefixo}-${each.key}"
  image_tag_mutability = "MUTABLE" # a tag `latest` é reescrita a cada push

  image_scanning_configuration {
    scan_on_push = true
  }

  force_delete = true # `terraform destroy` não deve falhar por imagem dentro

  tags = { Name = "${var.prefixo}-${each.key}" }
}

resource "aws_ecr_lifecycle_policy" "limpeza" {
  for_each   = aws_ecr_repository.imagem
  repository = each.value.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Guarda as 10 imagens mais recentes; o resto é crédito parado"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}
