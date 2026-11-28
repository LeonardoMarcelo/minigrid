# ---------------------------------------------------------------------------
# BACKEND DE ESTADO
# ---------------------------------------------------------------------------
# O state descreve a infraestrutura inteira e contém valores sensíveis. Fica
# no S3, cifrado — nunca no repositório, que aqui é PÚBLICO.
#
# Configuração PARCIAL de propósito: `bucket` e `key` vêm por `-backend-config`
# na linha de comando e na pipeline, a partir dos secrets. Assim o mesmo código
# serve a outra conta sem edição, e nada identificando a conta entra no git.
#
#   terraform init \
#     -backend-config="bucket=$AWS_BUCKET_NAME" \
#     -backend-config="key=$AWS_BUCKET_FILE" \
#     -backend-config="region=us-east-1"
# ---------------------------------------------------------------------------

terraform {
  backend "s3" {
    encrypt = true

    # Lock de estado nativo do S3 (Terraform >= 1.10). Impede dois `apply`
    # simultâneos corrompendo o state — o que importa aqui porque o trabalho é
    # em grupo e o state é compartilhado. Antes disso era preciso uma tabela
    # DynamoDB só para isso.
    use_lockfile = true
  }
}
