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
#
# O número não fica versionado: este repositório é público, e ID de conta em
# repositório público é matéria-prima de enumeração de role e de phishing de
# suporte. Ele é FIXADO NO PRIMEIRO USO em `.conta-aws`, que o .gitignore
# cobre, ou vem de CONTA_AWS no ambiente. A proteção continua inteira — ela só
# deixou de estar escrita onde qualquer pessoa lê.
RAIZ_REPO_COMUM="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ARQUIVO_CONTA="${ARQUIVO_CONTA:-$RAIZ_REPO_COMUM/.conta-aws}"
CONTA_ESPERADA="${CONTA_AWS:-}"
if [ -z "$CONTA_ESPERADA" ] && [ -r "$ARQUIVO_CONTA" ]; then
  # `tr -dc` porque o arquivo é escrito por este script mas editado por gente:
  # espaço ou nova linha a mais não deve virar "conta divergente".
  CONTA_ESPERADA="$(tr -dc '0-9' < "$ARQUIVO_CONTA")"
fi
REGIAO="${AWS_REGION:-us-east-1}"

exigir_comando() {
  command -v "$1" >/dev/null 2>&1 || morrer "comando '$1' não encontrado. $2"
}

exigir_conta_aws() {
  exigir_comando aws "Instale a AWS CLI: https://aws.amazon.com/cli/"
  local conta
  conta="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)" \
    || morrer "credencial AWS inválida ou ausente. Rode: aws configure"
  [ -n "$conta" ] || morrer "credencial AWS não devolveu conta. Rode: aws configure"
  if [ -z "$CONTA_ESPERADA" ]; then
    # Primeiro uso: fixa a conta ativa. Daqui em diante qualquer outra é
    # recusada, que é exatamente o que o número versionado garantia antes.
    printf '%s\n' "$conta" >"$ARQUIVO_CONTA"
    CONTA_ESPERADA="$conta"
    aviso "conta $conta fixada em .conta-aws (fora do git). Qualquer outra conta será recusada a partir de agora."
  fi
  [ "$conta" = "$CONTA_ESPERADA" ] \
    || morrer "conta AWS $conta, mas esperada $CONTA_ESPERADA. Confira o perfil ativo."
  ok "conta AWS $conta, região $REGIAO"
}
