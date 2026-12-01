#!/usr/bin/env python3
"""Gera docs/legendas-video.srt a partir da narração do roteiro.

Por que um gerador e não um .srt escrito à mão: antes de o vídeo existir,
qualquer marcação de tempo é estimativa. Depois de gravar, você sabe o
instante real em que cada cena começa — e aí só precisa trocar os números da
coluna `inicio` de CENAS e rodar isto de novo. O texto da narração não é
reescrito, o que evita a divergência clássica entre o roteiro e a legenda.

    ./scripts/gerar-legendas.py                    # usa os inícios estimados
    ./scripts/gerar-legendas.py --cena 3=215       # cena 3 começa em 3m35s
    ./scripts/gerar-legendas.py --cps 12           # narração mais lenta

A duração de cada legenda vem da velocidade de leitura (`--cps`, caracteres
por segundo). 14 é um ritmo de narração calma em português; locução apressada
fica perto de 17.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import textwrap

# Limites de legibilidade: duas linhas de no máximo 42 caracteres é o que cabe
# confortavelmente em tela cheia sem cobrir o terminal que está sendo gravado.
LARGURA = 42
LINHAS = 2
PAUSA = 0.35  # respiro entre falas, em segundos
MIN_DURACAO = 1.6
MAX_DURACAO = 7.0

# (número, título, início estimado em segundos, falas)
#
# Os inícios assumem o ritmo do roteiro em docs/VIDEO.md, com a demonstração
# conduzida por scripts/demo.sh. Ajuste com --cena N=SEGUNDOS depois de gravar.
CENAS: list[tuple[int, str, int, list[str]]] = [
    (
        0,
        "Abertura",
        0,
        [
            "MiniGrid: um middleware para executar tarefas em nós heterogêneos e virtualizados.",
            "O usuário submete uma tarefa e recebe um identificador.",
            "Ele não sabe, e não tem como saber, em que máquina ela vai rodar, "
            "em que arquitetura, nem em que ambiente virtual.",
            "Se o nó que a executava for desligado, ela retoma em outro, "
            "de outra arquitetura, do ponto onde parou.",
        ],
    ),
    (
        1,
        "Inicialização e registro no serviço de nomes",
        25,
        [
            "A infraestrutura inteira é código.",
            "Duas instâncias, uma x86 e uma ARM, a rede, "
            "o registro de imagens e o orçamento com alertas.",
            "O apply anterior, o gratuito, já tinha armado as guardas de custo: "
            "o alarme existe antes de haver o que gastar.",
            "Um arquivo docker-compose.yml, um docker compose up. "
            "Esta é a exigência do requisito G.",
            "Repare que nenhum trabalhador tem endereço configurado.",
            "Eles se registram sozinhos no serviço de nomes, e vão além: "
            "não escutam porta alguma, são consumidores de fila.",
            "Não há endereço para o cliente conhecer.",
            "E aqui estão as duas réplicas do coordenador. Só uma carrega a tag líder.",
            "Ela ganhou um lock de sessão no Consul.",
        ],
    ),
    (
        2,
        "Submissão por RPC e passagem pela fila",
        105,
        [
            "Submeter é uma chamada remota em gRPC, e ela é assíncrona: "
            "devolve o identificador na hora.",
            "O identificador voltou em milissegundos, para uma tarefa que vai levar minutos.",
            "O coordenador publicou na fila e respondeu.",
            "A fila é durável e as mensagens são persistentes.",
            "Se nenhum trabalhador estivesse de pé, a tarefa esperaria aqui: "
            "é o desacoplamento no tempo do requisito C.",
            "Acompanhar é um fluxo. O servidor empurra cada mudança de estado; "
            "o cliente não consulta em laço.",
            "E eu nunca passei endereço de coordenador nenhum para este comando, "
            "só o serviço de nomes.",
            "É a transparência de localização, e há um teste que verifica "
            "a assinatura da fachada para garantir que ela não aceite um endereço.",
        ],
    ),
    (
        3,
        "Dois tipos de ambiente virtualizado",
        175,
        [
            "O requisito D pede pelo menos dois tipos de virtualização, "
            "e ao menos um nó em arquitetura de processador diferente.",
            "Primeiro, contêiner x86_64.",
            "Segundo, contêiner aarch64, num processador Graviton. Sem emulação.",
            "E, curiosamente, o Graviton é mais barato por hora que o x86 equivalente.",
            "O terceiro ambiente é a JVM, uma máquina virtual de processo. "
            "E ela não está no docker-compose.",
            "O requisito G manda que o ambiente que não é contêiner seja iniciado por um script,",
            "e que o sistema funcione antes de ele existir.",
            "A tarefa está aceita, na fila, esperando. Isto é o oposto de ser recusada.",
            "Uma grade que rejeitasse trabalho por falta de nó adequado "
            "não teria desacoplamento no tempo nenhum.",
            "Agora ligo o trabalhador JVM.",
            "O sistema o absorveu sozinho. Ninguém reconfigurou nada, ninguém reiniciou nada.",
            "E não é um caso especial no código: trabalhadores são consumidores de fila,",
            "e o sistema nunca consulta uma lista de nós para decidir se aceita uma tarefa.",
            "Os três ambientes, medidos nesta infraestrutura: "
            "contêiner ARM nativo, 253 milissegundos.",
            "Contêiner x86 emulado, 341. JVM, 32 milissegundos.",
            "A JVM é a mais rápida porque o JIT compila o laço para código nativo.",
            "O contêiner emulado é o mais lento, e a diferença é o preço "
            "da tradução de instruções, não da virtualização em si.",
        ],
    ),
    (
        4,
        "Migração de tarefa em andamento",
        290,
        [
            "Agora o requisito E. Uma tarefa longa, e eu desligo o trabalhador no meio dela.",
            "Este é o checkpoint. Note que não há um único número de ponto flutuante aqui.",
            "O progresso é string decimal e os contadores são inteiros.",
            "E não é só convenção: há validação que recusa float e tuple "
            "na hora de gravar, no Python e no Java.",
            "O trabalhador recebeu SIGTERM. Antes de sair, "
            "cancelou o consumo, publicou migrada e devolveu a tarefa à fila.",
            "A ordem importa: cancelar o consumo primeiro é o que impede "
            "o broker de devolver a tarefa ao nó que está morrendo.",
            "Outro nó pegou a tarefa e retomou do progresso que está na tela.",
            "Não de zero. E o identificador não mudou.",
            "Para o cliente é a mesma tarefa: ele viu um evento migrada e o progresso continuar.",
            "E o resultado é idêntico ao de uma execução sem interrupção. "
            "Migrar não trocou correção por disponibilidade.",
            "Além do desligamento ordenado, a migração dispara por morte "
            "abrupta do nó, e aí quem devolve a tarefa é o broker;",
            "e por sobrecarga, quando o detector lê o cpu.max do cgroup "
            "e o trabalhador pede para ser substituído.",
            "Agora o caso mais forte: a mesma tarefa cruzando de ARM para x86 no meio da execução.",
            "A mesma tarefa, o mesmo identificador, o mesmo checkpoint, "
            "e duas arquiteturas de processador diferentes.",
            "O estado foi escrito num Graviton ARM e lido num Xeon x86.",
            "Isso só funciona porque o checkpoint é JSON com inteiros e strings.",
            "Nada de ponto flutuante, cuja representação eu não controlo, "
            "e nada de tupla, que não sobrevive à ida e volta em JSON.",
        ],
    ),
    (
        5,
        "Eleição de novo coordenador",
        400,
        [
            "Por último, o requisito F. Vou matar a réplica principal do coordenador.",
            "O líder morreu sem avisar ninguém. Não teria como: a morte foi abrupta.",
            "A sessão dele no Consul deixa de ser renovada, expira, e o Consul libera o lock.",
            "O standby, que estava parado numa consulta bloqueante, acorda e assume.",
            "Medido nestas instâncias: vinte a vinte e cinco segundos para a morte abrupta.",
            "E o número tem história: o documento de design prometia dez, o TTL da sessão,",
            "até descobrirmos que o Consul aplica até o dobro do TTL "
            "como margem antes de invalidar a sessão.",
            "Se a réplica sai de forma ordenada, ela própria libera o lock, "
            "e a troca leva dois segundos.",
            "O sistema não tem como distinguir um processo morto de um processo lento.",
            "O TTL é exatamente essa aposta: vinte e poucos segundos sem aceitar "
            "submissões, em troca de nunca ter dois líderes.",
            "E o cliente continua submetendo, sem reconfigurar nada. "
            "Ele resolve o líder pelo serviço de nomes a cada chamada.",
        ],
    ),
    (
        6,
        "Fechamento",
        455,
        [
            "Resumindo: o cliente submeteu tarefas sem nunca saber onde elas rodavam.",
            "Elas executaram em contêineres de duas arquiteturas diferentes "
            "e numa máquina virtual de processo.",
            "Uma delas trocou de nó no meio da execução e terminou correta.",
            "E o coordenador foi substituído sem a aplicação perceber.",
            "E tudo isso foi medido pelo interceptador do middleware: "
            "método, origem e tempo de resposta de cada chamada.",
            "O painel é outro processo e não enxerga a memória do coordenador, "
            "então cada registro viaja até aqui pela exchange de eventos.",
            "O requisito do interceptador servindo ao requisito da publicação e assinatura.",
            "E desligo as instâncias, porque crédito de nuvem não espera.",
        ],
    ),
]


def tempo_srt(segundos: float) -> str:
    if segundos < 0:
        segundos = 0.0
    total_ms = int(round(segundos * 1000))
    h, resto = divmod(total_ms, 3_600_000)
    m, resto = divmod(resto, 60_000)
    s, ms = divmod(resto, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def quebrar(fala: str) -> list[str]:
    """Divide uma fala em blocos de no máximo LINHAS linhas de LARGURA."""
    linhas = textwrap.wrap(fala, width=LARGURA)
    return ["\n".join(linhas[i : i + LINHAS]) for i in range(0, len(linhas), LINHAS)]


def duracao(texto: str, cps: float) -> float:
    bruta = len(texto.replace("\n", " ")) / cps
    return max(MIN_DURACAO, min(MAX_DURACAO, bruta))


INTERVALO_ENTRE_CENAS = 2.0


def gerar(cps: float, inicios: dict[int, int]) -> tuple[str, list[str]]:
    """Monta o SRT. Nunca produz legendas sobrepostas.

    O início de uma cena é o MAIOR entre o valor declarado (ou o passado em
    --cena) e o fim da cena anterior. Assim o valor declarado funciona como
    piso — "a cena 3 não começa antes dos 175s, porque a demonstração leva
    esse tempo" — sem que uma narração mais longa que o previsto empurre
    legendas uma por cima da outra.
    """
    blocos: list[str] = []
    avisos: list[str] = []
    n = 0
    fim_anterior = 0.0
    for numero, titulo, padrao, falas in CENAS:
        pedido = float(inicios.get(numero, padrao))
        inicio = max(pedido, fim_anterior)
        if inicio > pedido + 0.001:
            avisos.append(
                f"cena {numero} ({titulo}) adiada de {pedido:.0f}s para "
                f"{inicio:.0f}s: a narração da cena anterior não cabia"
            )
        relogio = inicio
        for fala in falas:
            for pedaco in quebrar(fala):
                dur = duracao(pedaco, cps)
                n += 1
                blocos.append(
                    f"{n}\n{tempo_srt(relogio)} --> {tempo_srt(relogio + dur)}\n{pedaco}\n"
                )
                relogio += dur + PAUSA
        fim_anterior = relogio + INTERVALO_ENTRE_CENAS
    return "\n".join(blocos), avisos


def principal() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--cena",
        action="append",
        default=[],
        metavar="N=SEGUNDOS",
        help="início real de uma cena, medido no vídeo gravado",
    )
    p.add_argument("--cps", type=float, default=14.0, help="caracteres por segundo")
    p.add_argument("--saida", default="docs/legendas-video.srt")
    args = p.parse_args()

    inicios: dict[int, int] = {}
    for par in args.cena:
        try:
            chave, valor = par.split("=", 1)
            inicios[int(chave)] = int(valor)
        except ValueError:
            print(f"erro: --cena espera N=SEGUNDOS, recebeu {par!r}", file=sys.stderr)
            return 2

    conteudo, avisos = gerar(args.cps, inicios)
    destino = pathlib.Path(args.saida)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(conteudo, encoding="utf-8")

    legendas = conteudo.count(" --> ")
    print(f"{legendas} legendas em {destino}")
    for aviso in avisos:
        print(f"  aviso: {aviso}")
    if avisos:
        print("\n  As marcações são estimativas até o vídeo existir. Depois de")
        print("  gravar, meça o início de cada cena e passe --cena N=SEGUNDOS.")
    return 0


if __name__ == "__main__":
    raise SystemExit(principal())
