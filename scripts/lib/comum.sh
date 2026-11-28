#!/usr/bin/env bash
# Funções compartilhadas pelos scripts do MiniGrid. Sem efeito ao ser lida.

AZUL='\033[0;34m'; VERDE='\033[0;32m'; AMARELO='\033[0;33m'
VERMELHO='\033[0;31m'; NEUTRO='\033[0m'

secao()  { printf "\n${AZUL}── %s ${NEUTRO}\n" "$*"; }
ok()     { printf "${VERDE}✓${NEUTRO} %s\n" "$*"; }
aviso()  { printf "${AMARELO}!${NEUTRO} %s\n" "$*"; }
erro()   { printf "${VERMELHO}✗${NEUTRO} %s\n" "$*" >&2; }
morrer() { erro "$*"; exit 1; }

# Conta AWS esperada. Rodar o Terraform na conta errada é o tipo de engano que
# só se descobre pela fatura, então todo script que toca a AWS confere.
CONTA_ESPERADA="${CONTA_AWS:-545620235885}"
REGIAO="${AWS_REGION:-us-east-1}"

exigir_comando() {
  command -v "$1" >/dev/null 2>&1 || morrer "comando '$1' não encontrado. $2"
}

exigir_conta_aws() {
  exigir_comando aws "Instale a AWS CLI: https://aws.amazon.com/cli/"
  local conta
  conta="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)" \
    || morrer "credencial AWS inválida ou ausente. Rode: aws configure"
  [ "$conta" = "$CONTA_ESPERADA" ] \
    || morrer "conta AWS $conta, mas esperada $CONTA_ESPERADA. Confira o perfil ativo."
  ok "conta AWS $conta, região $REGIAO"
}
