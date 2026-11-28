"""Executor de tarefas Python — o lado do trabalhador na mobilidade fraca.

O requisito E do enunciado pede que a tarefa chegue ao trabalhador como código
acompanhado dos dados, e que o trabalhador a instancie e execute no seu
ambiente virtual. É exatamente o que acontece aqui.

O código recebido é gravado em um arquivo temporário e carregado como módulo de
verdade, por `importlib`. Poderia ser compilado direto em um dicionário, mas o
módulo real rende duas coisas que valem o arquivo: o traceback de uma tarefa que
falha aponta arquivo e linha em vez de `<string>`, o que é a diferença entre
diagnosticar e adivinhar; e o caminho fica simétrico ao do trabalhador na JVM,
que grava o `.jar` e o carrega com um ClassLoader próprio. Dois ambientes, o
mesmo gesto.

O diretório temporário é, ele mesmo, um dos "recursos locais que precisam ser
reestabelecidos no destino" de que fala o requisito E: uma tarefa migrada não
herda nada dele, o trabalhador novo cria o seu.

SOBRE EXECUTAR CÓDIGO RECEBIDO PELA REDE. Isto é deliberado, é o requisito, e
não é um descuido que passou. A fronteira de isolamento deste sistema não é o
interpretador — é o contêiner, com limites de CPU, memória e número de
processos declarados no `docker-compose.yml`, mais o limite de tempo imposto
aqui. O relatório declara isso na seção de limitações. Um MiniGrid que se
recusasse a executar código enviado não cumpriria o enunciado.

A tarefa expõe sempre o mesmo contrato:

    def executar(entrada: dict, estado: dict | None, salvar) -> dict

onde `salvar(estado_novo, progresso)` é chamado entre blocos de trabalho.
`estado` é `None` na primeira execução e o último checkpoint quando a tarefa
está sendo retomada em outro nó.
"""

import importlib.util
import pathlib
import shutil
import signal
import tempfile
import threading
from collections.abc import Callable

from minigrid.tipos import (
    DescritorTarefa,
    PedidoDeMigracao,
    TarefaExcedeuTempo,
    TarefaFalhou,
)

LIMITE_PADRAO_S = 300


def _interromper_por_tempo(_sinal, _quadro):
    raise TarefaExcedeuTempo("a tarefa passou do limite de tempo e foi interrompida")


def _carregar_modulo(id_tarefa: str, fonte: str):
    """Grava a fonte recebida e a carrega como módulo. Devolve `(modulo, diretorio)`.

    O chamador é responsável por apagar o diretório — o módulo precisa que o
    arquivo continue existindo enquanto a tarefa roda, para o traceback poder
    ler a linha de origem.
    """
    diretorio = tempfile.mkdtemp(prefix=f"minigrid-{id_tarefa}-")
    nome = f"tarefa_{id_tarefa}".replace("-", "_")
    arquivo = pathlib.Path(diretorio) / f"{nome}.py"
    arquivo.write_text(fonte, encoding="utf-8")

    especificacao = importlib.util.spec_from_file_location(nome, arquivo)
    if especificacao is None or especificacao.loader is None:
        raise TarefaFalhou(f"tarefa {id_tarefa}: não foi possível preparar o módulo")
    modulo = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(modulo)
    return modulo, diretorio


def executar_tarefa(
    descritor: DescritorTarefa,
    estado_inicial: dict | None,
    salvar: Callable[[dict, str], None],
    limite_segundos: int = LIMITE_PADRAO_S,
) -> dict:
    """Carrega, instancia e executa a tarefa. Devolve o resultado.

    Levanta `TarefaExcedeuTempo` se passar de `limite_segundos`, e
    `TarefaFalhou` para qualquer outro problema — erro de sintaxe, ponto de
    entrada ausente, ou exceção levantada pela própria tarefa. Em todos os
    casos o processo chamador continua utilizável: é isso que mantém o
    trabalhador vivo e consumindo depois de uma tarefa ruim.

    PRECISA RODAR NA THREAD PRINCIPAL. O limite de tempo usa `SIGALRM`, e o
    Python só entrega sinal à thread principal. Não é limitação acidental, é
    restrição de arquitetura do trabalhador: as entregas AMQP chegam na thread
    do IOLoop do pika, que precisa devolver o controle rápido, então a execução
    tem de sair de lá de qualquer forma. Falhar aqui com uma mensagem clara é
    melhor que um `ValueError` do módulo `signal` em produção.
    """
    if threading.current_thread() is not threading.main_thread():
        raise TarefaFalhou(
            "executar_tarefa precisa rodar na thread principal: o limite de tempo "
            "depende de SIGALRM, que o Python só entrega lá. O trabalhador passa a "
            "tarefa da thread do IOLoop para a principal justamente por isto."
        )

    try:
        modulo, diretorio = _carregar_modulo(descritor.id_tarefa, descritor.codigo)
    except TarefaFalhou:
        raise
    except Exception as erro:
        raise TarefaFalhou(
            f"tarefa {descritor.id_tarefa}: o código não pôde ser carregado: {erro}"
        ) from erro

    ponto = getattr(modulo, descritor.ponto_de_entrada, None)
    if not callable(ponto):
        shutil.rmtree(diretorio, ignore_errors=True)
        raise TarefaFalhou(
            f"tarefa {descritor.id_tarefa}: o código não define uma função chamada "
            f"{descritor.ponto_de_entrada!r}"
        )

    anterior = signal.signal(signal.SIGALRM, _interromper_por_tempo)
    signal.setitimer(signal.ITIMER_REAL, limite_segundos)
    try:
        return ponto(descritor.entrada, estado_inicial, salvar)
    except PedidoDeMigracao:
        # CONTROLE DE FLUXO, não falha. Vem do `salvar` do trabalhador quando
        # o nó se detecta sobrecarregado, e atravessa o quadro da tarefa até
        # aqui. Sem este `raise` explícito ela cairia no `except Exception`
        # abaixo e chegaria ao trabalhador disfarçada de `TarefaFalhou` — a
        # tarefa seria marcada como falhada em vez de migrada.
        raise
    except TarefaFalhou:
        # Já é do domínio (inclusive TarefaExcedeuTempo); passa adiante.
        raise
    except Exception as erro:
        raise TarefaFalhou(f"tarefa {descritor.id_tarefa}: {erro}") from erro
    finally:
        # Desarmar o temporizador e devolver o tratador anterior, nesta ordem.
        # Sem isto, um alarme pendente de uma tarefa já encerrada explodiria no
        # meio da PRÓXIMA — e o defeito apareceria longe da causa.
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, anterior)
        shutil.rmtree(diretorio, ignore_errors=True)
