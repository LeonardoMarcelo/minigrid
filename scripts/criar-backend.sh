#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# BUCKET DE ESTADO DO TERRAFORM — passo de bootstrap, roda uma vez
# ---------------------------------------------------------------------------
# O state do Terraform descreve a infraestrutura inteira e contém valores
# sensíveis. Ele mora no S3, cifrado e versionado, nunca no repositório — que
# aqui é público.
#
# Este é um problema de ovo e galinha: o Terraform precisa de um bucket para
# guardar state, e criar o bucket com Terraform exigiria um state. Daí o
# script. IDEMPOTENTE: rodar de novo não quebra nada.
#
#   ./scripts/criar-backend.sh
# ---------------------------------------------------------------------------
set -euo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

exigir_conta_aws
BUCKET="${AWS_BUCKET_NAME:-minigrid-tfstate-${CONTA_ESPERADA}}"

secao "Bucket de state: $BUCKET"

if aws s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1; then
  ok "bucket já existe"
else
  # us-east-1 é a única região em que `create-bucket` NÃO aceita
  # LocationConstraint. Tratar isso aqui evita um erro obscuro.
  if [ "$REGIAO" = "us-east-1" ]; then
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGIAO" >/dev/null
  else
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGIAO" \
      --create-bucket-configuration "LocationConstraint=$REGIAO" >/dev/null
  fi
  ok "bucket criado"
fi

aws s3api put-bucket-versioning --bucket "$BUCKET" \
  --versioning-configuration Status=Enabled
ok "versionamento ligado (permite recuperar um state sobrescrito por engano)"

aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
ok "criptografia em repouso ligada"

aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  'BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true'
ok "acesso público bloqueado"

cat <<FIM

Pronto. Registre nos secrets do GitHub:

  gh secret set AWS_BUCKET_NAME --body "$BUCKET"
  gh secret set AWS_BUCKET_FILE --body "minigrid/demo/terraform.tfstate"

E para o Terraform local:

  export AWS_BUCKET_NAME="$BUCKET"
  export AWS_BUCKET_FILE="minigrid/demo/terraform.tfstate"
FIM
