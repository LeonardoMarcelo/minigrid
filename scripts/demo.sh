#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# ROTEIRO EXECUTÁVEL DA DEMONSTRAÇÃO
# ---------------------------------------------------------------------------
# Executa as cenas que o enunciado exige no vídeo, com pausas rotuladas para a
# narração. IDEMPOTENTE: pode rodar quantas vezes forem necessárias até a
# gravação sair boa.
#
#   ./scripts/demo.sh              # todas as cenas
#   ./scripts/demo.sh --cena 4     # só a migração
#   ./scripts/demo.sh --sem-pausa  # sem esperar tecla (para conferir que passa)
#   ./scripts/demo.sh --cena 4 --afinidade amd64   # migração num só terminal
#
# Cenas, na ordem do enunciado:
#   1  inicialização e registro dos trabalhadores no serviço de nomes
#   2  submissão por RPC e passagem pela fila
#   3  execução em dois tipos de ambiente, incluindo arquitetura diferente
#   4  migração de tarefa em andamento após desligar o trabalhador
#   5  eleição de novo coordenador após falha da réplica principal
# ---------------------------------------------------------------------------
set -uo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"
# shellcheck source=lib/comum.sh
. "$RAIZ/scripts/lib/comum.sh"

CENA=""
PAUSAR="sim"
# Fixa a arquitetura da tarefa da cena 4. Serve para quem só tem UM terminal:
# com a afinidade deste host, só o trabalhador local consome a tarefa, e a
# cena inteira acontece numa sessão. Sem a opção, a tarefa vai para a fila
# `qualquer` e pode cair no nó da outra instância.
AFINIDADE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --cena)      CENA="${2:?}"; shift 2 ;;
    --afinidade) AFINIDADE="${2:?}"; shift 2 ;;
    --sem-pausa) PAUSAR="nao"; shift ;;
    -h|--help)   awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' \
                   "${BASH_SOURCE[0]}"; exit 0 ;;
    *) morrer "opção desconhecida: $1" ;;
  esac
done

CLIENTE=(docker compose run --rm -T cliente)
rodar_cliente() { "${CLIENTE[@]}" "$@" 2>/dev/null; }

# Formatação em script à parte, e não em `python3 -c`: o one-liner que vivia
# aqui tinha erro de sintaxe e `|| true` o escondia por várias execuções.
mostrar_fila() {
  curl -s -u "${RABBITMQ_DEFAULT_USER:-minigrid}:${RABBITMQ_DEFAULT_PASS:-minigrid}" \
    "localhost:15672/api/queues/%2F/$1" \
    | python3 "$RAIZ/scripts/lib/mostrar_fila.py"
}

narrar() {
  printf "\n\033[1;36m▶ %s\033[0m\n" "$*"
  [ "$PAUSAR" = "sim" ] && { printf "  (enter para seguir) "; read -r _; }
  return 0
}

quer_cena() { [ -z "$CENA" ] || [ "$CENA" = "$1" ]; }

# ---------------------------------------------------------------------------
if quer_cena 1; then
  secao "CENA 1 — inicialização e registro no serviço de nomes"
  narrar "Os componentes sobem com UM comando: docker compose up -d"
  docker compose up -d --wait 2>&1 | tail -5
  docker compose ps --format '{{.Service}}\t{{.State}}'

  narrar "Os trabalhadores se REGISTRAM sozinhos. Nenhum tem endereço fixo."
  rodar_cliente trabalhadores

  narrar "O serviço de nomes também guarda quem é o coordenador LÍDER"
  # `python3` do sistema, e não `$RAIZ/.venv/bin/python`: na EC2 não há venv,
  # e a versão anterior falhava justamente onde a demonstração acontece.
  curl -s "localhost:8500/v1/health/service/coordenador?passing" \
    | python3 "$RAIZ/scripts/lib/mostrar_coordenadores.py" \
    || echo "  (nenhum coordenador registrado ainda)"
fi

# ---------------------------------------------------------------------------
if quer_cena 2; then
  secao "CENA 2 — submissão por RPC e passagem pela fila"
  narrar "Submeter devolve o identificador NA HORA, sem esperar a execução"
  ID="$(rodar_cliente submeter /tarefas/monte_carlo_pi.py \
        --entrada '{"amostras": 2000000, "semente": 7}' | tr -d '\r')"
  ok "id_tarefa = $ID"

  narrar "A tarefa passou pela FILA DURÁVEL. Veja na interface do RabbitMQ:"
  echo "  http://localhost:15672  (minigrid / minigrid)"
  mostrar_fila minigrid.tarefas.python.qualquer
  echo "  Os trabalhadores consomem na hora, então 'esperando' quase sempre é"
  echo "  zero — o que prova a travessia é 'publicadas', que só cresce."

  narrar "Acompanhar é um FLUXO: os estados chegam sem o cliente pedir"
  rodar_cliente acompanhar "$ID" | head -12
fi

# ---------------------------------------------------------------------------
if quer_cena 3; then
  secao "CENA 3 — dois tipos de ambiente virtualizado"
  narrar "Tarefa no CONTÊINER (arquitetura nativa deste host)"
  ID1="$(rodar_cliente submeter /tarefas/contar_primos.py \
         --entrada '{"inicio": 2, "fim": 200000}' | tr -d '\r')"
  rodar_cliente acompanhar "$ID1" | tail -3

  narrar "Tarefa com AFINIDADE de arquitetura: espera o nó certo aparecer"
  echo "  (na AWS: --afinidade arm64 vai para a EC2 Graviton)"
  rodar_cliente submeter /tarefas/monte_carlo_pi.py \
    --afinidade arm64 --entrada '{"amostras": 500000, "semente": 7}' | tr -d '\r'

  narrar "Tarefa na MÁQUINA VIRTUAL DE PROCESSO (JVM), fora de contêiner"
  rodar_cliente submeter /tarefas/MonteCarloPi.jar --runtime jvm || \
    aviso "gere o jar antes: ./scripts/gerar-tarefa-jvm.sh"
  echo
  echo "  A tarefa está ACEITA e ESPERANDO na fila. Confira:"
  # Espera o contador instantâneo refletir a publicação: a API de
  # gerenciamento atualiza em intervalos, e consultar logo após submeter
  # mostrava zero mesmo havendo mensagem — foi o que fez esta cena parecer
  # vazia no primeiro ensaio.
  for _ in $(seq 1 8); do
    n="$(curl -s -u minigrid:minigrid \
      'localhost:15672/api/queues/%2F/minigrid.tarefas.jvm.qualquer' \
      | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("messages_ready", 0))' 2>/dev/null || echo 0)"
    [ "$n" != "0" ] && break
    sleep 2
  done
  mostrar_fila minigrid.tarefas.jvm.qualquer
  echo
  echo "  O worker JVM roda na OUTRA instância (a Graviton), fora do compose —"
  echo "  é a exigência do requisito G. Ligue-o lá, por SSM:"
  echo "    sudo systemctl start minigrid-worker-jvm"
  echo "  e a tarefa é absorvida sozinha, sem ninguém reconfigurar nada."
fi

# ---------------------------------------------------------------------------
if quer_cena 4; then
  secao "CENA 4 — migração de tarefa em andamento"

  # 600 MILHÕES de amostras, e o número é cicatriz: com 8 milhões a tarefa
  # TERMINOU em 25 segundos nestas instâncias, antes de dar tempo de matar o
  # trabalhador — a cena não acontecia. Medido na AWS: ~1,6 milhão de
  # amostras por segundo, então 600 milhões dão uns 6 minutos de folga.
  narrar "Submete uma tarefa LONGA (600M amostras, ~6 min) para dar tempo"
  AFIN=()
  [ -n "$AFINIDADE" ] && { AFIN=(--afinidade "$AFINIDADE"); echo "  afinidade fixada: $AFINIDADE"; }
  ID="$(rodar_cliente submeter /tarefas/monte_carlo_pi.py "${AFIN[@]}" \
        --entrada '{"amostras": 600000000, "semente": 7}' | tr -d '\r')"
  ok "id_tarefa = $ID"

  narrar "Esperando o primeiro checkpoint"
  for _ in $(seq 1 60); do
    P="$(curl -s "localhost:8500/v1/kv/minigrid/checkpoints/$ID?raw=true" \
         | python3 -c 'import sys,json;print(json.load(sys.stdin).get("progresso","0.00"))' 2>/dev/null || echo "0.00")"
    [ "$P" != "0.00" ] && break
    sleep 2
  done
  ok "checkpoint em $P"

  narrar "O CHECKPOINT — repare: só inteiros, e progresso como STRING"
  curl -s "localhost:8500/v1/kv/minigrid/checkpoints/$ID?raw=true" \
    | python3 -m json.tool 2>/dev/null | head -12

  # Descobre QUEM está executando, em vez de supor. Na AWS a tarefa pode cair
  # no nó x86 ou no ARM, e matar o contêiner errado não demonstra nada.
  #
  # A identidade que importa é o TRABALHADOR, não a arquitetura. A versão
  # anterior comparava só a arquitetura e, num ensaio real, anunciou "retomou
  # em aarch64, no progresso 0.17" sem migração alguma ter acontecido: era o
  # MESMO trabalhador seguindo em frente. Migração entre dois nós da mesma
  # arquitetura também não mudaria o campo.
  ler_campo() {  # $1 = campo
    curl -s "localhost:8500/v1/kv/minigrid/tarefas/$ID/estado?raw=true" \
      | python3 -c "import sys,json; print(json.load(sys.stdin).get('$1',''))" 2>/dev/null
  }
  TRAB="$(ler_campo trabalhador)"
  ARQ="$(ler_campo arquitetura)"
  ok "executando em: $TRAB  ($ARQ)"

  if [ "$ARQ" = "$(uname -m)" ]; then
    narrar "DESLIGANDO o trabalhador local ($ARQ) — docker stop"
    docker stop minigrid-trabalhador >/dev/null
    ok "parado. A tarefa voltou à fila COM o checkpoint."
  else
    aviso "a tarefa caiu no nó $ARQ, que roda na OUTRA instância."
    echo "  Abra a segunda sessão SSM — o roteiro pede as duas — e rode LÁ:"
    echo "    docker stop minigrid-trabalhador-arm64"
    echo
    echo "  Se você só tem um terminal, cancele e rode fixando a arquitetura"
    echo "  deste host, que só o trabalhador local consome:"
    echo "    ./scripts/demo.sh --cena 4 --afinidade $(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')"
    narrar "Pare o contêiner na outra instância e pressione enter"
  fi

  narrar "Quem retomou, e de que progresso?"
  NOVO_TRAB=""; NOVA_ARQ=""; PROG=""
  for _ in $(seq 1 45); do
    NOVO_TRAB="$(ler_campo trabalhador)"
    [ -n "$NOVO_TRAB" ] && [ "$NOVO_TRAB" != "$TRAB" ] && break
    sleep 2
  done
  NOVA_ARQ="$(ler_campo arquitetura)"
  PROG="$(ler_campo progresso)"
  echo

  # Honestidade acima de tudo: se o trabalhador não mudou, NÃO houve migração,
  # e dizer que houve seria o pior defeito possível num roteiro de avaliação.
  if [ -z "$NOVO_TRAB" ] || [ "$NOVO_TRAB" = "$TRAB" ]; then
    aviso "nenhuma migração observada: segue o mesmo trabalhador ($TRAB)."
    echo "  O trabalhador que executava a tarefa não foi desligado. Desligue-o"
    echo "  e rode esta cena de novo — não há o que mostrar sem isso."
  else
    ok "MIGROU: $TRAB -> $NOVO_TRAB, retomando no progresso $PROG"
    echo "  O identificador da tarefa não mudou, e o progresso não voltou a zero."
    if [ -n "$NOVA_ARQ" ] && [ "$NOVA_ARQ" != "$ARQ" ]; then
      ok "E CRUZOU DE ARQUITETURA: $ARQ -> $NOVA_ARQ, do checkpoint $P"
      echo "  É a afirmação mais forte do projeto: o estado foi escrito numa"
      echo "  arquitetura e lido em outra, e o progresso seguiu de onde estava."
    fi
  fi

  narrar "Religando o trabalhador parado"
  docker start minigrid-trabalhador >/dev/null 2>&1 || true
fi

if quer_cena 5; then
  secao "CENA 5 — eleição de novo coordenador"

  ler_lider() {
    curl -s localhost:8500/v1/kv/minigrid/lider/endereco?raw=true \
      | python3 -c 'import sys,json;print(json.load(sys.stdin)["endereco"])' 2>/dev/null
  }

  narrar "Quem é o líder agora?"
  LIDER="$(ler_lider)"
  ok "líder = $LIDER"

  # Mata o líder REAL, não o `coordenador-1` por suposição. As duas réplicas
  # sobem iguais e qualquer uma pode vencer a disputa — a versão anterior
  # parava a `coordenador-1` sempre, e metade das vezes derrubava o standby,
  # o que não demonstra eleição nenhuma.
  ALVO="minigrid-${LIDER%%:*}"
  narrar "MATANDO o líder de verdade: $ALVO (SIGKILL — morte abrupta)"
  INICIO=$(date +%s)
  docker kill "$ALVO" >/dev/null 2>&1

  narrar "O standby assume sozinho. Ninguém avisou nada: o lock não foi liberado."
  for _ in $(seq 1 90); do
    NOVO="$(ler_lider)"
    [ -n "$NOVO" ] && [ "$NOVO" != "$LIDER" ] && break
    sleep 2
  done
  ok "novo líder = $NOVO  (em $(( $(date +%s) - INICIO ))s)"
  echo
  echo "  Medido na AWS, e vale explicar a diferença:"
  echo "    docker kill (SIGKILL, abrupto)  20-25s — espera o TTL da sessão expirar"
  echo "    docker stop (SIGTERM, ordenado)  ~2s  — o coordenador LIBERA o lock"
  echo "  O sistema não distingue processo morto de processo lento. O TTL é"
  echo "  exatamente essa aposta."

  narrar "E o cliente continua submetendo, SEM reconfigurar nada"
  rodar_cliente submeter /tarefas/contar_primos.py --entrada '{"inicio": 2, "fim": 50000}'

  narrar "Restaurando a réplica derrubada"
  docker start "$ALVO" >/dev/null 2>&1 || true
fi

secao "Fim"
echo "  Painel:   http://localhost:8080"
echo "  Consul:   http://localhost:8500"
echo "  RabbitMQ: http://localhost:15672"
