#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# VERIFICAÇÃO DE PRÉ-REQUISITOS — SOMENTE LEITURA
# ---------------------------------------------------------------------------
# Roda antes de qualquer coisa que toque a AWS. Não cria, não altera, não
# apaga nada: só confere que o ambiente está em condições e falha cedo, com
# instrução, em vez de deixar um `terraform apply` morrer no meio.
#
#   ./scripts/preflight.sh
# ---------------------------------------------------------------------------
set -uo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

FALHAS=0
falhou() { erro "$*"; FALHAS=$((FALHAS + 1)); }

secao "Ferramentas"
for par in "terraform:Instale: brew install terraform" \
           "docker:Instale o Docker Desktop" \
           "aws:Instale a AWS CLI" \
           "gh:Instale: brew install gh"; do
  cmd="${par%%:*}"; ajuda="${par#*:}"
  if command -v "$cmd" >/dev/null 2>&1; then ok "$cmd"; else falhou "$cmd ausente. $ajuda"; fi
done

secao "Versões"
if command -v terraform >/dev/null 2>&1; then
  v="$(terraform version -json 2>/dev/null | sed -n 's/.*"terraform_version": *"\([^"]*\)".*/\1/p')"
  [ "$v" = "1.17.2" ] && ok "Terraform $v" || aviso "Terraform $v (o CI fixa 1.17.2)"
fi
if command -v docker >/dev/null 2>&1; then
  docker info >/dev/null 2>&1 && ok "daemon do Docker respondendo" \
    || falhou "Docker instalado mas o daemon não responde"
fi

secao "Credencial AWS"
if command -v aws >/dev/null 2>&1; then
  conta="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"
  if [ -z "$conta" ]; then
    falhou "sem credencial AWS válida. Rode: aws configure"
  elif [ -z "$CONTA_ESPERADA" ]; then
    # Clone novo: ainda não há conta fixada, e isso não é falha. O primeiro
    # script de bootstrap fixa a conta ativa em .conta-aws.
    aviso "conta $conta ativa; ainda não fixada. O bootstrap a fixa em .conta-aws"
  elif [ "$conta" != "$CONTA_ESPERADA" ]; then
    falhou "conta $conta, esperada $CONTA_ESPERADA"
  else
    ok "conta $conta"
  fi
fi

secao "GitHub"
if command -v gh >/dev/null 2>&1; then
  gh auth status >/dev/null 2>&1 && ok "gh autenticado" || falhou "gh não autenticado. Rode: gh auth login"
fi

secao "Custo atual"
if [ -z "${conta:-}" ]; then
  aviso "sem credencial: não foi possível verificar o que está ligado"
else
  ligadas="$(aws ec2 describe-instances --region "$REGIAO" \
    --filters "Name=instance-state-name,Values=running" \
    --query 'length(Reservations[].Instances[])' --output text 2>/dev/null || echo "?")"
  if [ "$ligadas" = "0" ]; then
    ok "nenhuma instância EC2 ligada"
  else
    aviso "$ligadas instância(s) EC2 LIGADA(S) — rode ./scripts/custo.sh"
  fi
fi

echo
if [ "$FALHAS" -eq 0 ]; then
  ok "ambiente pronto"
  exit 0
fi
erro "$FALHAS verificação(ões) falharam; corrija antes de prosseguir"
exit 1
