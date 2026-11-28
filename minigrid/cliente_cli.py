"""Aplicação cliente do MiniGrid — a camada de aplicação do requisito A.

    python -m minigrid.cliente_cli submeter tarefas/monte_carlo_pi.py \
        --entrada '{"amostras": 4000000, "semente": 7}'
    python -m minigrid.cliente_cli acompanhar <id>
    python -m minigrid.cliente_cli estado <id>
    python -m minigrid.cliente_cli resultado <id> [--saida arquivo]
    python -m minigrid.cliente_cli trabalhadores

Repare no que esta aplicação conhece: o endereço do serviço de nomes, e nada
mais. Não há opção `--coordenador`, não há `--trabalhador`. Se houvesse, a
transparência de localização seria mentira — e o relatório declararia uma
propriedade que a linha de comando desmentiria.

A saída de `acompanhar` é a que aparece no vídeo de demonstração:

    instante                  estado        progresso  trabalhador@arquitetura
    2026-11-28T18:02:11.412Z  em_execucao        0.30  trab-arm64@aarch64
    2026-11-28T18:02:19.908Z  migrada            0.30  trab-arm64@aarch64
    2026-11-28T18:02:21.004Z  em_execucao        0.30  trab-amd64@x86_64
    2026-11-28T18:02:33.517Z  concluida          1.00  trab-amd64@x86_64

As duas linhas do meio são o requisito E inteiro em duas linhas de terminal:
a tarefa trocou de nó E de arquitetura, e o progresso não voltou a zero.
"""

import argparse
import base64
import json
import os
import pathlib
import sys

from minigrid.middleware.cliente import MiniGridCliente
from minigrid.tipos import Afinidade, Estado, ResolucaoFalhou, Runtime, Tarefa


def _cliente(args) -> MiniGridCliente:
    return MiniGridCliente(args.consul, tentativas=args.tentativas)


def _submeter(args) -> int:
    caminho = pathlib.Path(args.arquivo)
    if not caminho.is_file():
        print(f"arquivo de tarefa não encontrado: {caminho}", file=sys.stderr)
        return 2

    runtime = Runtime(args.runtime)

    # Como o código é lido depende do runtime, e isto não é detalhe: uma
    # tarefa Python é FONTE, uma tarefa JVM é BYTECODE. Ler um .jar como
    # texto UTF-8 falha com UnicodeDecodeError, e a mensagem não diria o
    # motivo real.
    if runtime is Runtime.JVM:
        codigo = base64.b64encode(caminho.read_bytes()).decode("ascii")
    else:
        try:
            codigo = caminho.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            print(
                f"{caminho} não é texto. Para enviar um .jar use --runtime jvm.",
                file=sys.stderr,
            )
            return 2

    # O ponto de entrada tem significados diferentes nos dois runtimes: nome
    # de função no Python, nome de CLASSE na JVM.
    ponto = args.ponto_de_entrada
    if runtime is Runtime.JVM and ponto == "executar":
        ponto = "br.minigrid.tarefas.MonteCarloPi"

    tarefa = Tarefa(
        runtime=runtime,
        codigo=codigo,
        ponto_de_entrada=ponto,
        entrada=json.loads(args.entrada) if args.entrada else {},
        afinidade=Afinidade(args.afinidade),
    )
    # Só o identificador na saída padrão, para `ID=$(... submeter ...)` no
    # script de demonstração funcionar sem precisar de filtro.
    print(_cliente(args).submeter(tarefa))
    return 0


def _acompanhar(args) -> int:
    print(f"{'instante':26} {'estado':13} {'progresso':>9}  trabalhador@arquitetura")
    terminal = None
    for evento in _cliente(args).acompanhar(args.id_tarefa):
        onde = f"{evento.trabalhador or '-'}@{evento.arquitetura or '-'}"
        print(
            f"{evento.instante:26} {evento.estado.value:13} {evento.progresso:9.2f}  {onde}",
            flush=True,
        )
        terminal = evento.estado
    return 0 if terminal is not Estado.FALHOU else 1


def _estado(args) -> int:
    print(_cliente(args).consultar_estado(args.id_tarefa).value)
    return 0


def _resultado(args) -> int:
    conteudo = _cliente(args).obter_resultado(args.id_tarefa)
    if args.saida:
        pathlib.Path(args.saida).write_bytes(conteudo)
        print(f"{len(conteudo)} bytes gravados em {args.saida}")
    else:
        sys.stdout.buffer.write(conteudo)
        sys.stdout.buffer.write(b"\n")
    return 0


def _trabalhadores(args) -> int:
    trabalhadores = _cliente(args).listar_trabalhadores()
    if not trabalhadores:
        print("nenhum trabalhador registrado no serviço de nomes")
        return 0
    print(f"{'id':38} {'arquitetura':12} {'ambiente':11} runtimes")
    for t in trabalhadores:
        print(f"{t.id:38} {t.arquitetura:12} {t.ambiente:11} {','.join(t.runtimes)}")
    return 0


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minigrid",
        description="Submete e acompanha tarefas no MiniGrid.",
        epilog="Não há opção para escolher coordenador ou trabalhador: quem decide é o middleware.",
    )
    parser.add_argument(
        "--consul",
        default=os.environ.get("CONSUL", "localhost:8500"),
        help="endereço do serviço de nomes (padrão: $CONSUL ou localhost:8500)",
    )
    parser.add_argument(
        "--tentativas",
        type=int,
        default=5,
        help="quantas vezes reresolver o líder antes de desistir (padrão: 5)",
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("submeter", help="submete um arquivo de tarefa")
    p.add_argument(
        "arquivo",
        help="arquivo .py (runtime python, lido como texto) "
        "ou .jar (runtime jvm, lido como bytes e codificado em base64)",
    )
    p.add_argument("--runtime", default="python", choices=[r.value for r in Runtime])
    p.add_argument(
        "--afinidade",
        default="qualquer",
        choices=[a.value for a in Afinidade],
        help="exigência de arquitetura; 'qualquer' é o caso normal",
    )
    p.add_argument("--ponto-de-entrada", dest="ponto_de_entrada", default="executar")
    p.add_argument("--entrada", help="parâmetros da tarefa em JSON")
    p.set_defaults(funcao=_submeter)

    p = sub.add_parser("acompanhar", help="segue os eventos até o estado terminal")
    p.add_argument("id_tarefa")
    p.set_defaults(funcao=_acompanhar)

    p = sub.add_parser("estado", help="consulta pontual do estado")
    p.add_argument("id_tarefa")
    p.set_defaults(funcao=_estado)

    p = sub.add_parser("resultado", help="recupera o resultado")
    p.add_argument("id_tarefa")
    p.add_argument("--saida", help="grava em arquivo em vez da saída padrão")
    p.set_defaults(funcao=_resultado)

    p = sub.add_parser("trabalhadores", help="lista os nós registrados (para inspeção)")
    p.set_defaults(funcao=_trabalhadores)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = construir_parser().parse_args(argv)
    try:
        return args.funcao(args)
    except ResolucaoFalhou as erro:
        # A aplicação nunca vê erro de gRPC; vê isto. É a transparência de
        # falhas terminando onde ela tem de terminar — no limite do que o
        # middleware consegue absorver.
        print(f"MiniGrid indisponível: {erro}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
