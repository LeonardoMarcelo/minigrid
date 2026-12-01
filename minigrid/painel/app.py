"""Painel de monitoramento — a segunda aplicação sobre o middleware.

Existe por duas razões, e as duas são do enunciado. O requisito C pede que as
mudanças de estado sejam divulgadas "de modo que vários clientes e um painel de
monitoramento possam acompanhá-las": o painel é a prova de que a publicação e
assinatura serve a mais de um assinante. E o requisito A pede um interceptador
que registre tempo de resposta e origem — o painel é onde esse registro fica
visível, em vez de enterrado em log.

É a peça que torna o vídeo possível. Sem ela, demonstrar migração significaria
narrar linhas de log; com ela, o estado `migrada` acende na tela.

Não assina o coordenador: assina a exchange de eventos DIRETAMENTE. É um
assinante igual a qualquer outro, e isso é deliberado — se ele passasse pelo
coordenador, não provaria nada sobre publicação e assinatura.
"""

import asyncio
import contextlib
import json
import logging
import os
import pathlib
from collections import deque
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

from minigrid.middleware import mensageria, transporte
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import NOME_SERVICO_COORDENADOR, NOME_SERVICO_TRABALHADOR
from minigrid.middleware.interceptadores import RegistroChamadas

registrador = logging.getLogger("minigrid.painel")

ESTATICO = pathlib.Path(__file__).parent / "estatico"
PREFIXO_TAREFAS = "minigrid/tarefas/"

# `chamadas_recebidas` é uma fila circular: o painel fica aberto por horas
# durante a demonstração e uma lista que cresce sem fim viraria vazamento.
_estado: dict = {
    "conexao": None,
    "canal": None,
    "chamadas": RegistroChamadas(),
    "chamadas_recebidas": deque(maxlen=200),
}


def _consul() -> ClienteConsul:
    return ClienteConsul(os.environ.get("CONSUL", "localhost:8500"))


@asynccontextmanager
async def ciclo_de_vida(_app: FastAPI):
    """Liga a assinatura ao subir e a desliga ao descer.

    `lifespan` e não os antigos `on_event`, que estão depreciados no FastAPI.
    A diferença que importa aqui: com um gerenciador de contexto, o
    encerramento acontece mesmo quando a subida falhou no meio — e o que está
    sendo aberto é uma conexão AMQP com thread de IOLoop própria, que
    sobreviveria ao processo se ninguém a fechasse.
    """
    await _assinar_eventos()
    try:
        yield
    finally:
        for chave in ("canal", "conexao"):
            alvo = _estado.get(chave)
            if alvo is not None:
                with contextlib.suppress(Exception):
                    alvo.close()


app = FastAPI(title="MiniGrid — painel", lifespan=ciclo_de_vida)


# Uma fila POR assinante SSE, e não uma fila compartilhada.
#
# Antes havia uma `asyncio.Queue` única para todos. `Queue.get()` entrega cada
# item a UM consumidor — é balanceamento de carga, não difusão. Com duas abas
# abertas (o caso da gravação: navegador e projetor), os eventos se dividiam
# entre elas e nenhuma via a sequência completa. O módulo cuja tese declarada é
# "a prova de que publicação/assinatura serve a mais de um assinante" falhava
# exatamente nisso, no último metro.
_assinantes: list[asyncio.Queue] = []


def _registrar_assinante() -> asyncio.Queue:
    fila: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _assinantes.append(fila)
    return fila


def _remover_assinante(fila: asyncio.Queue) -> None:
    # Sem isto, cada recarga de página deixa para trás uma fila que ninguém lê
    # e que o difusor continua alimentando.
    with contextlib.suppress(ValueError):
        _assinantes.remove(fila)


def _difundir(evento) -> None:
    """Entrega o evento a TODOS os assinantes."""
    for fila in list(_assinantes):
        _enfileirar(fila, evento)


async def _assinar_eventos() -> None:
    laco = asyncio.get_running_loop()

    url = os.environ.get("RABBITMQ", "amqp://minigrid:minigrid@localhost:5672/")
    conexao = transporte.conexao_amqp(url)
    canal = conexao.channel()
    mensageria.declarar_topologia(canal)

    def ao_receber(evento) -> None:
        # Chega na thread do IOLoop do pika; a fila do asyncio só pode ser
        # tocada pelo laço de eventos. `call_soon_threadsafe` é a ponte.
        with contextlib.suppress(RuntimeError):
            laco.call_soon_threadsafe(_difundir, evento)

    mensageria.assinar_eventos(canal, "tarefa.#", ao_receber)

    # As chamadas interceptadas vêm pela mesma exchange, de outro processo.
    def ao_receber_chamada(registro: dict) -> None:
        _estado["chamadas_recebidas"].append(registro)

    mensageria.assinar_chamadas(canal, ao_receber_chamada)
    _estado["conexao"], _estado["canal"] = conexao, canal
    registrador.info("painel assinando tarefa.# em %s", url)


def _enfileirar(fila: asyncio.Queue, evento) -> None:
    if fila.full():
        # Descarta o mais antigo em vez de bloquear: um navegador lento não
        # pode travar a assinatura e, com ela, o resto do painel.
        with contextlib.suppress(asyncio.QueueEmpty):
            fila.get_nowait()
    fila.put_nowait(evento)


@app.get("/saude")
async def saude() -> dict:
    return {"situacao": "ok"}


@app.get("/api/tarefas")
async def tarefas() -> list[dict]:
    """Estado de todas as tarefas, lido do KV do Consul.

    Lê do KV e não da memória do painel de propósito: o painel pode ser
    reiniciado ou aberto no meio, e o que ele mostra tem de ser a verdade do
    sistema, não o que ele por acaso presenciou.
    """
    consul = _consul()
    saida = []
    for chave in consul.kv_listar(PREFIXO_TAREFAS):
        if not chave.endswith("/estado"):
            continue
        registro = consul.kv_ler(chave)
        if not isinstance(registro, dict):
            continue
        saida.append(
            {
                "id_tarefa": chave[len(PREFIXO_TAREFAS) :].removesuffix("/estado"),
                **registro,
            }
        )
    saida.sort(key=lambda t: t.get("instante", ""), reverse=True)
    return saida


@app.get("/api/trabalhadores")
async def trabalhadores() -> list[dict]:
    consul = _consul()
    saida = []
    for instancia in consul.servicos_saudaveis(NOME_SERVICO_TRABALHADOR):
        servico = instancia["Service"]
        meta = servico.get("Meta") or {}
        saida.append(
            {
                "id": servico["ID"],
                "arquitetura": meta.get("arquitetura", ""),
                "ambiente": meta.get("ambiente", ""),
                "runtimes": [r for r in meta.get("runtimes", "").split(",") if r],
                "cpus": meta.get("cpus", ""),
                "memoria_mb": meta.get("memoria_mb", ""),
            }
        )
    return saida


@app.get("/api/coordenadores")
async def coordenadores() -> list[dict]:
    """As duas réplicas e qual delas é a líder. O requisito F na tela."""
    consul = _consul()
    return [
        {
            "id": i["Service"]["ID"],
            "endereco": f"{i['Service'].get('Address') or i['Node']['Address']}:"
            f"{i['Service'].get('Port', '')}",
            "lider": "lider" in (i["Service"].get("Tags") or []),
        }
        for i in consul.servicos_saudaveis(NOME_SERVICO_COORDENADOR)
    ]


@app.get("/api/catalogo")
async def catalogo() -> list[dict]:
    """Serviços oferecidos, nativos e legado, no mesmo formato (requisito A)."""
    consul = _consul()
    saida = []
    for chave in consul.kv_listar("minigrid/catalogo/"):
        registro = consul.kv_ler(chave)
        if isinstance(registro, dict):
            saida.append(registro)
    return saida


@app.get("/api/chamadas")
async def chamadas() -> list[dict]:
    """O que o interceptador capturou: método, origem e tempo de resposta.

    Vem do COORDENADOR, por assinatura — o painel é outro processo e não tem
    como enxergar a memória dele. É o requisito C servindo ao requisito A.
    """
    from dataclasses import asdict

    recebidas = list(reversed(_estado["chamadas_recebidas"]))
    locais = [asdict(c) for c in reversed(_estado["chamadas"].ultimas(100))]
    return (recebidas + locais)[:100]


@app.get("/eventos")
async def eventos():
    """Fluxo SSE com cada mudança de estado, na hora em que ela acontece."""

    async def gerar():
        # Fila própria desta conexão, removida ao desconectar. O
        # `sse_starlette` cancela este gerador quando o cliente cai, e o
        # `finally` é o que impede uma recarga de página de vazar uma fila que
        # o difusor continuaria alimentando para sempre.
        fila = _registrar_assinante()
        try:
            while True:
                evento = await fila.get()
                yield {
                    "event": "tarefa",
                    "data": json.dumps(
                        {
                            "id_tarefa": evento.id_tarefa,
                            "estado": evento.estado.value,
                            "instante": evento.instante,
                            "progresso": evento.progresso,
                            "trabalhador": evento.trabalhador,
                            "arquitetura": evento.arquitetura,
                            "detalhe": evento.detalhe,
                        },
                        ensure_ascii=False,
                    ),
                }
        finally:
            _remover_assinante(fila)

    return EventSourceResponse(gerar())


@app.get("/")
async def pagina():
    return FileResponse(ESTATICO / "index.html")
