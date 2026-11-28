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
while [ $# -gt 0 ]; do
  case "$1" in
    --cena)      CENA="${2:?}"; shift 2 ;;
    --sem-pausa) PAUSAR="nao"; shift ;;
    -h|--help)   sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) morrer "opção desconhecida: $1" ;;
  esac
done

CLIENTE=(docker compose run --rm -T cliente)
rodar_cliente() { "${CLIENTE[@]}" "$@" 2>/dev/null; }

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
  curl -s localhost:8500/v1/health/service/coordenador?passing \
    | python3 -c 'import sys,json
for i in json.load(sys.stdin):
    s=i["Service"]
    papel = "LIDER" if "lider" in (s.get("Tags") or []) else "standby"
    print(f"  {s[chr(34)+chr(34)] if False else s[list(s)[0]]}" if False else f"  {s[chr(73)+chr(68)] if False else s[chr(73)+chr(68)]:22} {papel}")' 2>/dev/null \
    || curl -s localhost:8500/v1/health/service/coordenador?passing | python3 -m json.tool | head -20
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
  curl -s -u minigrid:minigrid \
    'localhost:15672/api/queues/%2F/minigrid.tarefas.python.qualquer' \
    | python3 -c 'import sys,json;d=json.load(sys.stdin);print(f"  prontas={d.get(\"messages_ready\",0)} em_voo={d.get(\"messages_unacknowledged\",0)}")' 2>/dev/null || true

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
  echo "  Inicie o worker com:  ./scripts/iniciar-worker-jvm.sh"
  echo "  O sistema funciona ANTES dele existir — e o absorve quando aparece."
fi

# ---------------------------------------------------------------------------
if quer_cena 4; then
  secao "CENA 4 — migração de tarefa em andamento"
  narrar "Submete uma tarefa LONGA para dar tempo de interrompê-la"
  ID="$(rodar_cliente submeter /tarefas/monte_carlo_pi.py \
        --entrada '{"amostras": 20000000, "semente": 7}' | tr -d '\r')"
  ok "id_tarefa = $ID"

  narrar "Esperando o progresso passar de zero (checkpoint gravado)"
  for _ in $(seq 1 40); do
    P="$(curl -s "localhost:8500/v1/kv/minigrid/checkpoints/$ID?raw=true" \
         | python3 -c 'import sys,json;print(json.load(sys.stdin).get("progresso","0.00"))' 2>/dev/null || echo "0.00")"
    [ "$P" != "0.00" ] && break
    sleep 1
  done
  ok "checkpoint em $P"

  narrar "DESLIGANDO o trabalhador que está executando — docker stop"
  docker stop minigrid-trabalhador >/dev/null
  ok "trabalhador parado. A tarefa foi devolvida à fila COM o checkpoint."

  narrar "Religando: outro trabalhador retoma de $P, NÃO do zero"
  docker start minigrid-trabalhador >/dev/null
  rodar_cliente acompanhar "$ID" | tail -8
  echo
  echo "  Observe: o progresso retoma de ~$P. O id da tarefa não mudou."
fi

# ---------------------------------------------------------------------------
if quer_cena 5; then
  secao "CENA 5 — eleição de novo coordenador"
  narrar "Quem é o líder agora?"
  LIDER="$(curl -s localhost:8500/v1/kv/minigrid/lider/endereco?raw=true \
           | python3 -c 'import sys,json;print(json.load(sys.stdin)["endereco"])' 2>/dev/null)"
  ok "líder = $LIDER"

  narrar "MATANDO a réplica principal — docker stop coordenador-1"
  docker stop minigrid-coordenador-1 >/dev/null

  narrar "O standby assume sozinho. Medido: ~25s (TTL 10s + margem do Consul)"
  INICIO=$(date +%s)
  for _ in $(seq 1 60); do
    NOVO="$(curl -s localhost:8500/v1/kv/minigrid/lider/endereco?raw=true \
            | python3 -c 'import sys,json;print(json.load(sys.stdin)["endereco"])' 2>/dev/null || echo "")"
    [ -n "$NOVO" ] && [ "$NOVO" != "$LIDER" ] && break
    sleep 1
  done
  ok "novo líder = $NOVO  (em $(( $(date +%s) - INICIO ))s)"

  narrar "E o cliente continua submetendo, SEM reconfigurar nada"
  rodar_cliente submeter /tarefas/contar_primos.py --entrada '{"inicio": 2, "fim": 50000}'

  narrar "Restaurando a réplica"
  docker start minigrid-coordenador-1 >/dev/null
fi

secao "Fim"
echo "  Painel:   http://localhost:8080"
echo "  Consul:   http://localhost:8500"
echo "  RabbitMQ: http://localhost:15672"
