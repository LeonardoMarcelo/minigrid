#!/usr/bin/env bash
# Para as instâncias do MiniGrid. Use sempre que terminar de usar.
#   ./scripts/desligar.sh
set -euo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"
exigir_conta_aws

IDS=$(aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Project,Values=minigrid" \
            "Name=instance-state-name,Values=running" \
  --query 'Reservations[].Instances[].InstanceId' --output text)

if [ -z "$IDS" ]; then
  ok "nenhuma instância ligada. Nada a fazer."
  exit 0
fi

secao "Parando: $IDS"
# `stop`, não `terminate`: o disco e o estado do Consul sobrevivem, e religar
# leva um minuto em vez de um bootstrap inteiro.
# shellcheck disable=SC2086
aws ec2 stop-instances --region "$REGIAO" --instance-ids $IDS >/dev/null
# shellcheck disable=SC2086
aws ec2 wait instance-stopped --region "$REGIAO" --instance-ids $IDS
ok "paradas"

cat <<'FIM'

Economia: ~US$ 0,068/h.
Continua cobrando: ~US$ 3,20/mês pelos dois volumes EBS (20 GB cada).
Para zerar também isso, destrua tudo:
  terraform -chdir=terraform/environments/demo destroy
FIM
