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

ID_NUCLEO=$(aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Papel,Values=nucleo" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)

cat <<FIM

As interfaces NÃO têm URL pública, de propósito: o security group não abre
porta nenhuma para a internet. O Consul não tem autenticação e a interface do
RabbitMQ usa credencial de desenvolvimento — deixá-los alcançáveis daria, a um
IP comprometido, leitura e escrita no estado das tarefas.

O acesso é por túnel do SSM, que autentica pelo IAM e trafega cifrado. Abra um
terminal por interface que quiser ver, e deixe rodando:

  # Painel
  aws ssm start-session --target ${ID_NUCLEO} \\
    --document-name AWS-StartPortForwardingSession \\
    --parameters '{"portNumber":["8080"],"localPortNumber":["8080"]}'

  # Consul
  aws ssm start-session --target ${ID_NUCLEO} \\
    --document-name AWS-StartPortForwardingSession \\
    --parameters '{"portNumber":["8500"],"localPortNumber":["8500"]}'

  # RabbitMQ   (usuário minigrid, senha no .env da instância)
  aws ssm start-session --target ${ID_NUCLEO} \\
    --document-name AWS-StartPortForwardingSession \\
    --parameters '{"portNumber":["15672"],"localPortNumber":["15672"]}'

Com o túnel aberto, no navegador: http://localhost:8080 (e 8500, e 15672).

Para entrar na instância:
  aws ssm start-session --target ${ID_NUCLEO}
  sudo -i && cd /opt/minigrid

O relógio começou: ~US\$ 0,068/h com as duas ligadas.
Ao terminar:  ./scripts/desligar.sh
FIM
