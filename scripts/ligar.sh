#!/usr/bin/env bash
# Liga as instâncias do MiniGrid e espera estarem prontas.
#   ./scripts/ligar.sh
set -euo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"
exigir_conta_aws

secao "Ligando"
IDS=$(aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Project,Values=minigrid" \
            "Name=instance-state-name,Values=stopped" \
  --query 'Reservations[].Instances[].InstanceId' --output text)

if [ -z "$IDS" ]; then
  aviso "nenhuma instância parada. Já estão ligadas, ou não foram criadas."
  aviso "Para criar: terraform apply -var='criar_instancias=true'"
  exit 0
fi

# shellcheck disable=SC2086
aws ec2 start-instances --region "$REGIAO" --instance-ids $IDS >/dev/null
ok "iniciando: $IDS"
# shellcheck disable=SC2086
aws ec2 wait instance-running --region "$REGIAO" --instance-ids $IDS
ok "em execução"

secao "Endereços"
aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Project,Values=minigrid" \
            "Name=instance-state-name,Values=running" \
  --query 'Reservations[].Instances[].{Papel:Tags[?Key==`Papel`]|[0].Value,Arq:Architecture,IP:PublicIpAddress}' \
  --output table

IP=$(aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Papel,Values=nucleo" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)

cat <<FIM

  Painel     http://${IP}:8080
  Consul     http://${IP}:8500
  RabbitMQ   http://${IP}:15672   (minigrid / minigrid)

O relógio começou: ~US\$ 0,068/h com as duas ligadas.
Ao terminar:  ./scripts/desligar.sh
FIM
