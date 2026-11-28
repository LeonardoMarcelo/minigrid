provider "aws" {
  region = var.regiao

  # `default_tags` aplica estas tags a TODO recurso criado por este provider,
  # inclusive os que nenhum módulo tagueia. É o que permite ao `custo.sh`
  # atribuir gasto sem depender de ninguém lembrar de tagear — e o que torna
  # possível responder "quanto este projeto custou" com um número.
  default_tags {
    tags = {
      Project     = "minigrid"
      Environment = "demo"
      ManagedBy   = "terraform"
      Repository  = "github.com/LeonardoMarcelo/minigrid"
    }
  }
}
