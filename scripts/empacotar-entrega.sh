#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# EMPACOTAMENTO DA ENTREGA
# ---------------------------------------------------------------------------
# Gera minigrid-entrega.zip com o que o enunciado pede, e FALHA se encontrar
# algo que não deveria sair daqui — segredo, state do Terraform, histórico do
# git. A verificação é o ponto do script: zipar é fácil, zipar sem vazar não.
#
#   ./scripts/empacotar-entrega.sh
# ---------------------------------------------------------------------------
set -euo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

ZIP="minigrid-entrega.zip"
rm -f "$ZIP"

secao "Verificações antes de empacotar"

exigir_comando zip "Instale: brew install zip"

[ -f README.md ] || morrer "README.md ausente"
[ -f RELATORIO.md ] || morrer "RELATORIO.md ausente"
[ -f docker-compose.yml ] || morrer "docker-compose.yml ausente"
[ -f docs/VIDEO.md ] || morrer "docs/VIDEO.md ausente"
ok "artefatos obrigatórios presentes"

QUANTOS_COMPOSE=$(ls docker-compose*.y*ml 2>/dev/null | wc -l | tr -d ' ')
[ "$QUANTOS_COMPOSE" = "1" ] || morrer "requisito G: esperado 1 compose, achados $QUANTOS_COMPOSE"
ok "um único docker-compose.yml"

if [ ! -f diagrama/arquitetura.png ]; then
  aviso "diagrama/arquitetura.png ausente. Gere com:"
  aviso "  npx -y @mermaid-js/mermaid-cli -i diagrama/arquitetura.mmd -o diagrama/arquitetura.png -b white -w 2400"
fi

secao "Empacotando"
zip -r -q "$ZIP" . \
  -x '.git/*' \
  -x '.venv/*' \
  -x '.superpowers/*' \
  -x '**/__pycache__/*' \
  -x '**/.pytest_cache/*' \
  -x '**/.ruff_cache/*' \
  -x '**/*.pyc' \
  -x '.env' \
  -x '**/.terraform/*' \
  -x '**/*.tfstate' \
  -x '**/*.tfstate.*' \
  -x '**/*.tfplan' \
  -x 'worker-jvm/target/*' \
  -x 'minigrid/api_gerada/*_pb2*' \
  -x '**/.DS_Store' \
  -x '.conta-aws' \
  -x '**/*.auto.tfvars' \
  -x '*.egg-info/*' \
  -x 'desc.md' \
  -x "$ZIP"
ok "$(du -h "$ZIP" | cut -f1) em $ZIP"

secao "Conferindo o que entrou"
VAZOU=0
verificar_ausencia() {
  local padrao="$1" rotulo="$2"
  if unzip -l "$ZIP" | grep -qE "$padrao"; then
    erro "VAZOU: $rotulo"
    unzip -l "$ZIP" | grep -E "$padrao" | head -3
    VAZOU=1
  else
    ok "sem $rotulo"
  fi
}

verificar_ausencia '\.git/'           "histórico do git"
verificar_ausencia '\.venv/'          "ambiente virtual"
verificar_ausencia '/\.env$|^\s+[0-9]+.*\s\.env$' "arquivo .env"
verificar_ausencia 'tfstate'          "state do Terraform"
verificar_ausencia '\.terraform/'     "cache do Terraform"
verificar_ausencia '\.pem$|\.key$'    "chave privada"
verificar_ausencia '_pb2'             "stubs gerados"
# Os dois arquivos de valor LOCAL: a conta fixada e o IP de casa de cada um.
verificar_ausencia '\.conta-aws'      "ID da conta AWS"
verificar_ausencia 'auto\.tfvars'     "IPs do grupo"
# `egg-info` é metadado de build e embute o README INTEIRO em PKG-INFO. Uma
# cópia velha continua carregando o texto de antes de qualquer limpeza — foi
# assim que o ID da conta sobreviveu à primeira varredura.
verificar_ausencia 'egg-info'         "metadado de build"

# Varredura de conteúdo: procura o padrão de chave de acesso da AWS em
# qualquer arquivo de texto do zip. Caro, mas é a verificação que importa.
secao "Varredura de credencial no conteúdo"
TMP="$(mktemp -d)"
unzip -q "$ZIP" -d "$TMP"
if grep -rIlE 'AKIA[0-9A-Z]{16}' "$TMP" 2>/dev/null | head -5 | grep -q .; then
  erro "VAZOU: padrão de chave de acesso da AWS encontrado:"
  grep -rIlE 'AKIA[0-9A-Z]{16}' "$TMP" 2>/dev/null | head -5
  VAZOU=1
else
  ok "nenhuma chave de acesso da AWS no conteúdo"
fi

# E o número da conta. Procura o valor EXATO que está fixado nesta máquina, em
# vez de um padrão de doze dígitos: o padrão genérico acusaria hashes e marcas
# de tempo, e um verificador que grita sem motivo deixa de ser lido.
if [ -n "$CONTA_ESPERADA" ]; then
  if grep -rIlF "$CONTA_ESPERADA" "$TMP" 2>/dev/null | head -5 | grep -q .; then
    erro "VAZOU: o ID da conta AWS aparece no conteúdo:"
    grep -rIlF "$CONTA_ESPERADA" "$TMP" 2>/dev/null | head -5
    VAZOU=1
  else
    ok "o ID da conta AWS não aparece no conteúdo"
  fi
else
  aviso "conta não fixada nesta máquina; varredura do ID pulada"
fi
rm -rf "$TMP"

echo
if [ "$VAZOU" -eq 0 ]; then
  ok "$ZIP pronto para entrega"
  echo
  echo "  Não esqueça de incluir o VÍDEO (ou o link dele) junto à submissão."
  exit 0
fi
erro "há vazamento no pacote; corrija antes de entregar"
rm -f "$ZIP"
exit 1
