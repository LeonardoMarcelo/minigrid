terraform {
  # Mesma versão exata do CI e da máquina de desenvolvimento: divergência aqui
  # vira "o plano funciona na minha máquina" e quebra na pipeline.
  required_version = "1.17.2"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
}
