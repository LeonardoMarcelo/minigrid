#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# JAR DA TAREFA DE EXEMPLO PARA O RUNTIME JVM
# ---------------------------------------------------------------------------
# O cliente submete uma tarefa JVM enviando um .jar — é o requisito E
# (mobilidade fraca) com bytecode no lugar de fonte Python. Este script produz
# esse .jar.
#
# Ele é separado do jar do WORKER de propósito: o worker é a infraestrutura que
# recebe e executa; este é a CARGA, enviada pela rede a cada submissão.
#
#   ./scripts/gerar-tarefa-jvm.sh
#   # produz minigrid/tarefas_exemplo/MonteCarloPi.jar
# ---------------------------------------------------------------------------
set -euo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

for candidato in "${JAVA_HOME:-}/bin/javac" \
                 /opt/homebrew/opt/openjdk@21/bin/javac \
                 /usr/lib/jvm/java-21-amazon-corretto/bin/javac \
                 "$(command -v javac 2>/dev/null || true)"; do
  if [ -n "$candidato" ] && [ -x "$candidato" ]; then
    JAVAC="$candidato"
    JAR="${candidato%/javac}/jar"
    break
  fi
done
[ -n "${JAVAC:-}" ] || morrer "javac não encontrado. Instale o JDK 21."

DESTINO="minigrid/tarefas_exemplo/MonteCarloPi.jar"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

secao "Compilando a tarefa"
# A tarefa implementa `TarefaMiniGrid`, então precisa da interface no
# classpath — mas NÃO a embute no jar: quem a fornece é o worker que vai
# carregá-la. Jar de carga carrega carga, não infraestrutura.
mkdir -p "$TMP/classes"
"$JAVAC" -d "$TMP/classes" \
  -cp "worker-jvm/src/main/java" \
  worker-jvm/src/main/java/br/minigrid/jvm/TarefaMiniGrid.java \
  worker-jvm/tarefas/src/br/minigrid/tarefas/MonteCarloPi.java

# Só a classe da tarefa entra no jar.
rm -rf "$TMP/classes/br/minigrid/jvm"

"$JAR" --create --file "$DESTINO" -C "$TMP/classes" .
ok "$DESTINO ($(du -h "$DESTINO" | cut -f1))"

echo
echo "Submeter com:"
echo "  docker compose run --rm cliente submeter /tarefas/MonteCarloPi.jar \\"
echo "    --runtime jvm --ponto-de-entrada br.minigrid.tarefas.MonteCarloPi \\"
echo "    --entrada '{\"amostras\": 4000000, \"semente\": 7}'"
