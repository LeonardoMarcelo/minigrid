#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# TAXA DE CONSUMO AGORA — SOMENTE LEITURA
# ---------------------------------------------------------------------------
# Não é a sua fatura: é a VELOCIDADE com que o crédito está sendo consumido
# neste momento. O Cost Explorer mostra o passado com até 24h de atraso; isto
# mostra o presente, que é o que permite agir.
#
#   ./scripts/custo.sh [--credito 50]
# ---------------------------------------------------------------------------
set -uo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

CREDITO="50"
while [ $# -gt 0 ]; do
  case "$1" in
    --credito) CREDITO="${2:?}"; shift 2 ;;
    -h|--help) sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) morrer "opção desconhecida: $1" ;;
  esac
done

exigir_conta_aws

# Preços de us-east-1, on-demand Linux, conferidos em 28/11/2026.
preco_de() {
  case "$1" in
    t3.medium) echo "0.0416" ;;
    t3.small)  echo "0.0208" ;;
    t4g.small) echo "0.0168" ;;
    t4g.micro) echo "0.0084" ;;
    *)         echo "0.0500" ;;  # estimativa conservadora para o desconhecido
  esac
}

secao "Instâncias EC2"
TOTAL="0"
LIGADAS=0
while read -r id tipo estado papel arq; do
  [ -z "${id:-}" ] && continue
  if [ "$estado" = "running" ]; then
    p="$(preco_de "$tipo")"
    TOTAL="$(echo "$TOTAL + $p" | bc -l)"
    LIGADAS=$((LIGADAS + 1))
    printf "  %-22s %-12s %-10s %-8s US\$ %s/h\n" "$papel" "$tipo" "$estado" "$arq" "$p"
  else
    printf "  %-22s %-12s %-10s %-8s US\$ 0 (só o disco)\n" "$papel" "$tipo" "$estado" "$arq"
  fi
done < <(aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Project,Values=minigrid" \
            "Name=instance-state-name,Values=running,stopped,pending" \
  --query 'Reservations[].Instances[].[InstanceId,InstanceType,State.Name,Tags[?Key==`Papel`]|[0].Value,Architecture]' \
  --output text 2>/dev/null)

[ "$LIGADAS" -eq 0 ] && ok "nenhuma instância ligada"

secao "IPs públicos"
# A AWS cobra por TODO endereço IPv4 público desde fevereiro de 2024, inclusive
# os atribuídos automaticamente a instância ligada. É fácil esquecer disso.
IPS="$(aws ec2 describe-instances --region "$REGIAO" \
  --filters "Name=tag:Project,Values=minigrid" "Name=instance-state-name,Values=running" \
  --query 'length(Reservations[].Instances[?PublicIpAddress!=null][])' --output text 2>/dev/null || echo 0)"
if [ "${IPS:-0}" -gt 0 ]; then
  IP_CUSTO="$(echo "$IPS * 0.005" | bc -l)"
  TOTAL="$(echo "$TOTAL + $IP_CUSTO" | bc -l)"
  printf "  %d endereço(s) IPv4 × US\$ 0,005/h = US\$ %.4f/h\n" "$IPS" "$IP_CUSTO"
else
  ok "nenhum"
fi

secao "Volumes EBS"
# Cobrado mesmo com a instância DESLIGADA. É o custo que não para, e o motivo
# pelo qual "desligar" não é o mesmo que "não gastar".
GB="$(aws ec2 describe-volumes --region "$REGIAO" \
  --filters "Name=tag:Project,Values=minigrid" \
  --query 'sum(Volumes[].Size)' --output text 2>/dev/null || echo 0)"
[ "$GB" = "None" ] && GB=0
EBS_MES="$(echo "${GB:-0} * 0.08" | bc -l)"
printf "  %s GB × US\$ 0,08/GB-mês = US\$ %.2f/mês (continua com tudo desligado)\n" "${GB:-0}" "$EBS_MES"

secao "Resumo"
printf "  Taxa agora:        US\$ %.4f/hora\n" "$TOTAL"
printf "  Se ficar 24h:      US\$ %.2f\n" "$(echo "$TOTAL * 24" | bc -l)"
printf "  Se ficar 30 dias:  US\$ %.2f\n" "$(echo "$TOTAL * 24 * 30" | bc -l)"
printf "  Disco (fixo):      US\$ %.2f/mês\n" "$EBS_MES"

if [ "$(echo "$TOTAL > 0" | bc -l)" = "1" ]; then
  HORAS="$(echo "$CREDITO / $TOTAL" | bc -l)"
  printf "\n  Crédito de US\$ %s dura %.0f horas (%.1f dias) neste ritmo.\n" \
    "$CREDITO" "$HORAS" "$(echo "$HORAS / 24" | bc -l)"
  aviso "há recurso cobrando. Ao terminar: ./scripts/desligar.sh"
else
  ok "nada cobrando por hora agora"
fi
