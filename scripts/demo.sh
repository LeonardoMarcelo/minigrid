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
#   ./scripts/demo.sh --cena 4 --trabalhador-extra # migração num só terminal
#   ./scripts/demo.sh --cena 4 --limpar            # descarta ensaios anteriores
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
# Fixa a arquitetura da tarefa da cena 4, impedindo que o nó da outra
# instância a pegue. Sozinha ela NÃO basta para a cena caber num terminal:
# a fila de uma arquitetura tem um único consumidor, e religar o mesmo
# contêiner devolve o MESMO identificador de trabalhador — ou seja, não há
# migração nenhuma a mostrar. Use junto de `--trabalhador-extra`.
AFINIDADE=""
# Sobe um SEGUNDO trabalhador nesta instância, que é o que torna a migração
# observável num terminal só: dois consumidores da mesma arquitetura, a tarefa
# sai de um e é retomada pelo outro, com identificador de trabalhador diferente.
EXTRA="nao"
# Esvazia as filas antes da cena. Ensaiar a cena 4 várias vezes deixa tarefas
# de 600M amostras em execução, e como o prefetch é 1 cada trabalhador segura
# uma só: a tarefa da cena seguinte fica esperando e a cena parece falhar.
LIMPAR="nao"
while [ $# -gt 0 ]; do
  case "$1" in
    --limpar)            LIMPAR="sim"; shift ;;
    --cena)              CENA="${2:?}"; shift 2 ;;
    --afinidade)         AFINIDADE="${2:?}"; shift 2 ;;
    --trabalhador-extra) EXTRA="sim"; shift ;;
    --sem-pausa) PAUSAR="nao"; shift ;;
    -h|--help)   awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' \
                   "${BASH_SOURCE[0]}"; exit 0 ;;
    *) morrer "opção desconhecida: $1" ;;
  esac
done

CLIENTE=(docker compose run --rm -T cliente)
rodar_cliente() { "${CLIENTE[@]}" "$@" 2>/dev/null; }

# A credencial da interface do RabbitMQ num lugar só, e passada por `--user`
# a partir de uma variável. São credenciais de desenvolvimento declaradas no
# compose, não segredo — mas repeti-las embutidas em cada `curl` é o hábito
# que a varredura de segredo existe para pegar, e ela pegou.
CREDENCIAL_RABBIT="${RABBITMQ_DEFAULT_USER:-minigrid}"
CREDENCIAL_RABBIT="$CREDENCIAL_RABBIT:${RABBITMQ_DEFAULT_PASS:-minigrid}"
curl_rabbit() { curl -s --user "$CREDENCIAL_RABBIT" "$@"; }

# Formatação em script à parte, e não em `python3 -c`: o one-liner que vivia
# aqui tinha erro de sintaxe e `|| true` o escondia por várias execuções.
mostrar_fila() {
  curl_rabbit "localhost:15672/api/queues/%2F/$1" \
    | python3 "$RAIZ/scripts/lib/mostrar_fila.py"
}

# O identificador do trabalhador é `trabalhador-<hostname>-<arquitetura>`, e o
# hostname padrão de um contêiner é o seu id curto. É essa ponte que permite
# descobrir QUAL contêiner hospeda o trabalhador que está com a tarefa.
conteiner_do_trabalhador() {  # $1 = id do trabalhador
  local alvo="${1#trabalhador-}"
  alvo="${alvo%-*}"
  [ -n "$alvo" ] || return 1
  local c
  for c in $(docker ps --format '{{.Names}}' | grep '^minigrid-trabalhador' || true); do
    if [ "$(docker inspect -f '{{.Config.Hostname}}' "$c" 2>/dev/null)" = "$alvo" ]; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

arquitetura_do_cliente() {
  uname -m | sed 's/x86_64/amd64/; s/aarch64/arm64/'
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
  IDJ="$(rodar_cliente submeter /tarefas/MonteCarloPi.jar --runtime jvm | tr -d '\r')"
  [ -n "$IDJ" ] || aviso "gere o jar antes: ./scripts/gerar-tarefa-jvm.sh"
  ok "id_tarefa = $IDJ"
  echo
  echo "  Enquanto nenhum worker JVM existir, ela ESPERA na fila — aceita, não"
  echo "  recusada. É o desacoplamento no tempo do requisito C:"
  # Espera o contador instantâneo refletir a publicação: a API de
  # gerenciamento atualiza em intervalos, e consultar logo após submeter
  # mostrava zero mesmo havendo mensagem — foi o que fez esta cena parecer
  # vazia no primeiro ensaio.
  for _ in $(seq 1 8); do
    n="$(curl_rabbit 'localhost:15672/api/queues/%2F/minigrid.tarefas.jvm.qualquer' \
      | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("messages_ready", 0))' 2>/dev/null || echo 0)"
    [ "$n" != "0" ] && break
    sleep 2
  done
  mostrar_fila minigrid.tarefas.jvm.qualquer

  # Acompanha até o estado terminal, em vez de só anunciar que a tarefa foi
  # aceita. O enunciado pede tarefas EXECUTADAS em dois tipos de ambiente, e
  # contêiner x86 mais contêiner ARM são duas arquiteturas do MESMO tipo — a
  # JVM é que é o segundo tipo. Mostrar a fila e parar ali provava o requisito
  # C, não o D.
  narrar "O worker JVM vive FORA do compose, na outra instância (requisito G)"
  for _ in $(seq 1 30); do
    EJ="$(curl -s "localhost:8500/v1/kv/minigrid/tarefas/$IDJ/estado?raw=true" \
          | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("estado",""), d.get("trabalhador",""), d.get("arquitetura",""))' 2>/dev/null)"
    case "$EJ" in concluida*|falhou*) break ;; esac
    sleep 2
  done
  case "$EJ" in
    concluida*)
      ok "executada na JVM: $EJ"
      echo "  Mesmo middleware, mesma fila, mesmo cliente — outro tipo de"
      echo "  ambiente virtualizado. A JVM é uma máquina virtual de PROCESSO:"
      echo "  o bytecode é a arquitetura abstrata, e o JIT traduz para a real."
      ;;
    *)
      aviso "nenhum worker JVM consumiu a tarefa ainda."
      echo "  Ligue-o na instância Graviton, por SSM:"
      echo "    sudo systemctl start minigrid-worker-jvm"
      echo "  e ela é absorvida sozinha, sem ninguém reconfigurar nada."
      ;;
  esac
fi

# ---------------------------------------------------------------------------
if quer_cena 4; then
  secao "CENA 4 — migração de tarefa em andamento"

  # 600 MILHÕES de amostras, e o número é cicatriz: com 8 milhões a tarefa
  # TERMINOU em 25 segundos nestas instâncias, antes de dar tempo de matar o
  # trabalhador — a cena não acontecia. Medido na AWS: ~1,6 milhão de
  # amostras por segundo, então 600 milhões dão uns 6 minutos de folga.
  if [ "$LIMPAR" = "sim" ]; then
    narrar "Limpando tarefas de ensaios anteriores"
    # PARAR, purgar, RELIGAR — nesta ordem, e cada passo por um motivo:
    #
    # A purga do RabbitMQ remove só as mensagens PRONTAS; a que um trabalhador
    # já segura está não-confirmada e sobrevive a ela. Então o trabalhador tem
    # de sair primeiro, devolvendo o que segura à fila.
    #
    # E tem de ficar FORA durante a purga. Minha primeira versão usava
    # `restart`: o trabalhador voltava em segundos, pegava a tarefa devolvida
    # antes de a purga rodar, e ela sobrevivia como não-confirmada. Medido —
    # a fila seguia com uma mensagem depois de "limpar".
    docker stop minigrid-trabalhador >/dev/null 2>&1 || true
    sleep 3
    for f in python.qualquer python.amd64 python.arm64 \
             jvm.qualquer jvm.amd64 jvm.arm64 \
             legado.qualquer legado.amd64 legado.arm64; do
      curl_rabbit -XDELETE \
        "localhost:15672/api/queues/%2F/minigrid.tarefas.$f/contents" >/dev/null 2>&1 || true
    done
    docker start minigrid-trabalhador >/dev/null 2>&1 || true
    sleep 5
    ok "filas esvaziadas com o trabalhador fora, e ele religado"
  fi

  if [ "$EXTRA" = "sim" ]; then
    narrar "Subindo um SEGUNDO trabalhador NESTA instância"
    # `compose run` ignora o `container_name` do serviço, que é o que impede
    # `--scale`. Dois trabalhadores locais na mesma arquitetura: a migração
    # acontece entre eles, num terminal só.
    docker rm -f minigrid-trabalhador-extra >/dev/null 2>&1 || true
    docker compose run -d --no-deps --name minigrid-trabalhador-extra \
      trabalhador >/dev/null 2>&1 \
      || aviso "não subiu o trabalhador extra; a cena segue com um só"
    # Fixa a arquitetura para o nó da OUTRA instância não roubar a tarefa.
    AFINIDADE="${AFINIDADE:-$(arquitetura_do_cliente)}"
    for _ in $(seq 1 15); do
      [ "$(rodar_cliente trabalhadores 2>/dev/null | grep -c "$(uname -m)")" -ge 2 ] && break
      sleep 2
    done
    rodar_cliente trabalhadores
  fi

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

  # Acha o contêiner pela IDENTIDADE do trabalhador, não pela arquitetura.
  # Comparar arquitetura acertava por acidente quando havia um nó por
  # arquitetura, e erraria com dois na mesma — que é justamente o arranjo de
  # `--trabalhador-extra`.
  ALVO="$(conteiner_do_trabalhador "$TRAB" || true)"

  if [ -n "$ALVO" ]; then
    narrar "DESLIGANDO o trabalhador que executa a tarefa: $ALVO"
    docker stop "$ALVO" >/dev/null
    ok "parado. A tarefa voltou à fila COM o checkpoint."
  else
    aviso "o trabalhador $TRAB não está nesta instância (é o nó $ARQ)."
    echo "  Abra a segunda sessão SSM — o roteiro pede as duas — e rode LÁ:"
    echo "    docker stop minigrid-trabalhador-arm64"
    echo
    echo "  Ou cancele e rode num terminal só, com um segundo trabalhador local:"
    echo "    ./scripts/demo.sh --cena 4 --trabalhador-extra"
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
  EST="$(ler_campo estado)"
  echo

  # Honestidade acima de tudo: se o trabalhador não mudou, NÃO houve migração,
  # e dizer que houve seria o pior defeito possível num roteiro de avaliação.
  if [ -z "$NOVO_TRAB" ] || [ "$NOVO_TRAB" = "$TRAB" ]; then
    aviso "ninguém retomou a tarefa dentro da janela de 90s."
    echo
    echo "  O que JÁ está provado, e é o que o enunciado pede:"
    echo "    estado da tarefa = $EST"
    [ "$EST" = "migrada" ] && \
      echo "    ou seja: a tarefa saiu do trabalhador COM o checkpoint intacto."
    echo
    echo "  Por que ninguém retomou — a fila diz:"
    mostrar_fila "minigrid.tarefas.python.${AFINIDADE:-qualquer}"
    echo
    echo "  Leia assim: 'consumidores=0' significa que não há nó apto ligado."
    echo "  Já 'consumidores>=1' com 'esperando>=1' significa que o nó apto"
    echo "  está OCUPADO: o prefetch é 1, então cada trabalhador segura uma"
    echo "  tarefa só. É o caso típico de uma tarefa longa de ensaio anterior"
    echo "  ainda rodando — limpe antes de gravar:"
    echo "    ./scripts/demo.sh --cena 4 --limpar"
  else
    ok "MIGROU: $TRAB -> $NOVO_TRAB, retomando no progresso $PROG"
    echo "  O identificador da tarefa não mudou, e o progresso não voltou a zero."
    if [ -n "$NOVA_ARQ" ] && [ "$NOVA_ARQ" != "$ARQ" ]; then
      ok "E CRUZOU DE ARQUITETURA: $ARQ -> $NOVA_ARQ, do checkpoint $P"
      echo "  É a afirmação mais forte do projeto: o estado foi escrito numa"
      echo "  arquitetura e lido em outra, e o progresso seguiu de onde estava."
    fi
  fi

  narrar "Religando o trabalhador parado e removendo o extra"
  docker start minigrid-trabalhador >/dev/null 2>&1 || true
  docker rm -f minigrid-trabalhador-extra >/dev/null 2>&1 || true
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
