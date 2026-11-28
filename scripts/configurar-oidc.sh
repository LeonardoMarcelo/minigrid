#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# CONFIANÇA ENTRE O GITHUB E A AWS — bootstrap, roda uma vez
# ---------------------------------------------------------------------------
# Cria o provedor OIDC e a role que o GitHub Actions assume. Depois disto,
# NENHUMA chave de acesso estática existe neste projeto: o GitHub emite um
# token de curta duração, a AWS o troca por credencial temporária, e a
# credencial expira em uma hora.
#
# Isto importa porque o repositório é PÚBLICO. Chave estática em secret de
# repositório público é um acidente esperando a primeira configuração errada.
#
#   ./scripts/configurar-oidc.sh
# ---------------------------------------------------------------------------
set -euo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

exigir_conta_aws

REPO="${REPO_GITHUB:-LeonardoMarcelo/minigrid}"
NOME_ROLE="minigrid-github-actions"
PROVEDOR="token.actions.githubusercontent.com"
ARN_PROVEDOR="arn:aws:iam::${CONTA_ESPERADA}:oidc-provider/${PROVEDOR}"

secao "Provedor OIDC"
if aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$ARN_PROVEDOR" >/dev/null 2>&1; then
  ok "provedor já existe"
else
  aws iam create-open-id-connect-provider \
    --url "https://${PROVEDOR}" \
    --client-id-list "sts.amazonaws.com" \
    --thumbprint-list "6938fd4d98bab03faadb97b34396831e3780aea1" >/dev/null
  ok "provedor criado"
fi

secao "Role $NOME_ROLE"
# A condição `sub` restringe a confiança a ESTE repositório. Sem ela qualquer
# repositório do GitHub poderia assumir a role — é o erro de configuração mais
# comum com OIDC, e o mais caro.
POLITICA_CONFIANCA=$(cat <<JSON
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "Federated": "${ARN_PROVEDOR}" },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": { "${PROVEDOR}:aud": "sts.amazonaws.com" },
      "StringLike": { "${PROVEDOR}:sub": "repo:${REPO}:*" }
    }
  }]
}
JSON
)

if aws iam get-role --role-name "$NOME_ROLE" >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$NOME_ROLE" \
    --policy-document "$POLITICA_CONFIANCA"
  ok "role já existia; confiança atualizada para repo:${REPO}"
else
  aws iam create-role --role-name "$NOME_ROLE" \
    --description "MiniGrid: CI/CD via OIDC, sem chave estatica" \
    --assume-role-policy-document "$POLITICA_CONFIANCA" >/dev/null
  ok "role criada"
fi

secao "Permissões"
# Escopo do que o CI de fato precisa. Não é `*:*`: a role publica imagem,
# aplica Terraform e manda comando por SSM, e nada além disso.
POLITICA=$(cat <<'JSON'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ImagensNoECR",
      "Effect": "Allow",
      "Action": [
        "ecr:GetAuthorizationToken", "ecr:BatchCheckLayerAvailability",
        "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage",
        "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload", "ecr:PutImage",
        "ecr:DescribeRepositories", "ecr:DescribeImages",
        "ecr:CreateRepository", "ecr:DeleteRepository",
        "ecr:PutLifecyclePolicy", "ecr:GetLifecyclePolicy",
        "ecr:DeleteLifecyclePolicy", "ecr:TagResource",
        "ecr:ListTagsForResource", "ecr:PutImageScanningConfiguration",
        "ecr:ListImages", "ecr:BatchDeleteImage"
      ],
      "Resource": "*"
    },
    {
      "Sid": "InfraestruturaPorTerraform",
      "Effect": "Allow",
      "Action": [
        "ec2:*", "iam:CreateRole", "iam:DeleteRole", "iam:GetRole",
        "iam:PassRole", "iam:TagRole", "iam:ListRolePolicies",
        "iam:AttachRolePolicy", "iam:DetachRolePolicy",
        "iam:ListAttachedRolePolicies", "iam:PutRolePolicy",
        "iam:DeleteRolePolicy", "iam:GetRolePolicy",
        "iam:CreateInstanceProfile", "iam:DeleteInstanceProfile",
        "iam:GetInstanceProfile", "iam:AddRoleToInstanceProfile",
        "iam:RemoveRoleFromInstanceProfile", "iam:TagInstanceProfile",
        "budgets:*", "ssm:GetParameter", "ssm:GetParameters",
        "ssm:DescribeParameters"
      ],
      "Resource": "*"
    },
    {
      "Sid": "ImplantacaoPorSSM",
      "Effect": "Allow",
      "Action": [
        "ssm:SendCommand", "ssm:GetCommandInvocation",
        "ssm:ListCommandInvocations", "ssm:DescribeInstanceInformation"
      ],
      "Resource": "*"
    },
    {
      "Sid": "EstadoDoTerraform",
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": ["arn:aws:s3:::minigrid-tfstate-*", "arn:aws:s3:::minigrid-tfstate-*/*"]
    },
    { "Sid": "Identidade", "Effect": "Allow", "Action": "sts:GetCallerIdentity", "Resource": "*" }
  ]
}
JSON
)

aws iam put-role-policy --role-name "$NOME_ROLE" \
  --policy-name minigrid-cicd --policy-document "$POLITICA"
ok "política aplicada"

ARN="arn:aws:iam::${CONTA_ESPERADA}:role/${NOME_ROLE}"
BUCKET_SUGERIDO="${AWS_BUCKET_NAME:-minigrid-tfstate-${CONTA_ESPERADA}}"
cat <<FIM

Pronto. Registre os quatro segredos no GitHub:

  gh secret set AWS_ROLE_ARN    --body "$ARN"
  gh secret set AWS_BUCKET_NAME --body "$BUCKET_SUGERIDO"
  gh secret set AWS_BUCKET_FILE --body "minigrid/demo/terraform.tfstate"
  gh secret set EMAIL_ALERTA    --body "SEU-EMAIL"   # alertas de orçamento

Opcional, só se for rodar o apply pelo workflow em vez da sua máquina:

  gh secret set IPS_PERMITIDOS  --body '["SEU.IP/32"]'

Nenhuma chave de acesso foi criada. Confirme com:

  aws iam list-access-keys
FIM
