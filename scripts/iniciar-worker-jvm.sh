#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# TRABALHADOR EM MÁQUINA VIRTUAL DE PROCESSO
# ---------------------------------------------------------------------------
# O requisito G do enunciado manda que "o ambiente virtualizado que não for
# contêiner deve ser iniciado por um script documentado no README". Este é o
# script, e ele é a razão pela qual este trabalhador NÃO está no
# docker-compose.yml.
#
#   ./scripts/iniciar-worker-jvm.sh                      # local
#   ./scripts/iniciar-worker-jvm.sh --consul 10.0.1.5:8500 \
#                                   --rabbitmq amqp://u:s@10.0.1.5:5672/
#
# O sistema funciona ANTES de este worker existir, e passa a usá-lo no instante
# em que ele começa a consumir — nenhuma reconfiguração, nenhum reinício de
# ninguém. É o requisito G pedindo exatamente isso: "o sistema deve funcionar
# normalmente mesmo antes de esse trabalhador se registrar, absorvendo-o assim
# que ele aparecer no serviço de nomes."
#
# Para ver isso acontecer: suba o núcleo, submeta uma tarefa com
# `--runtime jvm`, veja-a esperar na fila, e então rode este script.
# ---------------------------------------------------------------------------
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"

# --- 1. Carrega o .env ANTES de calcular qualquer padrão -------------------
# A ordem aqui decidia se o worker JVM na EC2-B falava com o Consul certo.
# A versão anterior calculava `CONSUL_PADRAO` com o `${CONSUL:-localhost}`
# ANTES de ler o .env, então o arquivo nunca tinha efeito: o systemd chama
# este script sem argumentos, e o worker ia para `localhost:8500` — que na
# EC2-B até respondia, porque havia um Consul local subindo por engano. Ele
# ficava `active (running)`, logando normalmente, e nunca via a fila real.
#
# Precedência, da mais forte para a mais fraca:
#   argumento de linha de comando > variável já exportada no ambiente > .env
if [ -f .env ]; then
  # Guarda o que veio do ambiente, para o .env não sobrescrever uma escolha
  # explícita de quem chamou.
  _CONSUL_DO_AMBIENTE="${CONSUL:-}"
  _RABBITMQ_DO_AMBIENTE="${RABBITMQ:-}"
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
  [ -n "$_CONSUL_DO_AMBIENTE" ] && CONSUL="$_CONSUL_DO_AMBIENTE"
  [ -n "$_RABBITMQ_DO_AMBIENTE" ] && RABBITMQ="$_RABBITMQ_DO_AMBIENTE"
fi

CONSUL_PADRAO="${CONSUL:-localhost:8500}"
RABBITMQ_PADRAO="${RABBITMQ:-amqp://minigrid:minigrid@localhost:5672/}"
LIMITE="${LIMITE_TAREFA_SEGUNDOS:-300}"
MEMORIA="${XMX_WORKER_JVM:-256m}"

while [ $# -gt 0 ]; do
  case "$1" in
    --consul)   CONSUL_PADRAO="${2:?}"; shift 2 ;;
    --rabbitmq) RABBITMQ_PADRAO="${2:?}"; shift 2 ;;
    --limite)   LIMITE="${2:?}"; shift 2 ;;
    --memoria)  MEMORIA="${2:?}"; shift 2 ;;
    -h|--help)
      sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *) echo "opção desconhecida: $1" >&2; exit 2 ;;
  esac
done

# --- 2. Verifica o Java -----------------------------------------------------
# Procura o JDK 21 em caminhos conhecidos antes de confiar no PATH: em máquina
# de desenvolvimento é comum haver uma JVM mais antiga à frente no PATH, e o
# erro de versão apareceria como falha de compilação incompreensível.
for candidato in \
    "${JAVA_HOME:-}/bin/java" \
    /opt/homebrew/opt/openjdk@21/bin/java \
    /usr/lib/jvm/java-21-amazon-corretto/bin/java \
    /usr/lib/jvm/java-21-openjdk-amd64/bin/java \
    /usr/lib/jvm/java-21-openjdk-arm64/bin/java \
    "$(command -v java 2>/dev/null || true)"; do
  if [ -n "$candidato" ] && [ -x "$candidato" ]; then
    JAVA="$candidato"
    break
  fi
done

if [ -z "${JAVA:-}" ]; then
  cat >&2 <<'AJUDA'
ERRO: nenhum Java encontrado.

Este trabalhador é a máquina virtual de processo do requisito D e precisa de
JDK 21. Instale com um destes:

  macOS          brew install openjdk@21
  Amazon Linux   sudo dnf install -y java-21-amazon-corretto-devel
  Debian/Ubuntu  sudo apt-get install -y openjdk-21-jdk
AJUDA
  exit 1
fi

VERSAO="$("$JAVA" -version 2>&1 | head -1 | sed -n 's/.*version "\([0-9]*\).*/\1/p')"
if [ "${VERSAO:-0}" -lt 21 ]; then
  echo "ERRO: Java ${VERSAO} encontrado em $JAVA, mas são necessários 21+." >&2
  exit 1
fi

# --- 3. Compila se o jar não existir ---------------------------------------
JAR="worker-jvm/target/worker-jvm.jar"
if [ ! -f "$JAR" ]; then
  echo "jar ausente; compilando com Maven..."
  if ! command -v mvn >/dev/null 2>&1; then
    cat >&2 <<'AJUDA'
ERRO: Maven não encontrado, e o jar ainda não foi construído.

  macOS          brew install maven
  Amazon Linux   sudo dnf install -y maven
  Debian/Ubuntu  sudo apt-get install -y maven

Ou construa em outra máquina e copie worker-jvm/target/worker-jvm.jar
AJUDA
    exit 1
  fi
  ( cd worker-jvm && JAVA_HOME="$(dirname "$(dirname "$JAVA")")" mvn -q -DskipTests package )
fi

# --- 4. Sobe ---------------------------------------------------------------
echo "trabalhador JVM: consul=${CONSUL_PADRAO} rabbitmq=${RABBITMQ_PADRAO%@*}@... -Xmx${MEMORIA}"
echo "(arquitetura: $("$JAVA" -XshowSettings:properties -version 2>&1 | sed -n 's/ *os.arch = //p'))"

exec env \
  CONSUL="$CONSUL_PADRAO" \
  RABBITMQ="$RABBITMQ_PADRAO" \
  LIMITE_TAREFA_SEGUNDOS="$LIMITE" \
  "$JAVA" "-Xmx${MEMORIA}" -jar "$JAR"
