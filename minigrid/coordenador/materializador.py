"""Materialização do estado das tarefas no KV do Consul.

As DUAS réplicas do coordenador rodam isto, inclusive a que não é líder. É
essa redundância que faz a eleição ser útil em vez de apenas formal: quando o
standby assume, ele já tem todo o estado das tarefas materializado e continua
de onde o anterior parou. Se só o líder escrevesse, o novo líder acordaria
cego, e tarefas em andamento ficariam órfãs.

A exchange de eventos é transiente de propósito (ver `mensageria`): perder um
evento de progresso é irrelevante. A DURABILIDADE do estado está aqui, no KV,
e é isto que `ConsultarEstado` lê.
"""

import logging
import threading

from minigrid.coordenador.servidor import chave_estado, chave_metadados
from minigrid.middleware import mensageria
from minigrid.middleware.consul import ClienteConsul
from minigrid.tipos import Estado, Evento

registrador = logging.getLogger("minigrid.materializador")


class Materializador:
    """Assina todos os eventos de tarefa e grava o estado no serviço de nomes."""

    def __init__(self, consul: ClienteConsul, conexao):
        self._consul = consul
        self._conexao = conexao
        self._canal = None
        self._parar = threading.Event()

    def iniciar(self) -> None:
        self._canal = self._conexao.channel()
        mensageria.declarar_topologia(self._canal)
        mensageria.assinar_eventos(self._canal, "tarefa.#", self._gravar)

    def _gravar(self, evento: Evento) -> None:
        try:
            self._consul.kv_escrever(
                chave_estado(evento.id_tarefa),
                {
                    "estado": evento.estado.value,
                    "progresso": evento.progresso,
                    "instante": evento.instante,
                    "trabalhador": evento.trabalhador,
                    "arquitetura": evento.arquitetura,
                    "detalhe": evento.detalhe,
                },
            )
            if evento.estado is Estado.CONCLUIDA and evento.detalhe:
                # O trabalhador manda a URI do resultado no detalhe do evento
                # de conclusão; o `ObterResultado` do coordenador lê daqui.
                metadados = self._consul.kv_ler(chave_metadados(evento.id_tarefa)) or {}
                metadados["uri_resultado"] = evento.detalhe
                self._consul.kv_escrever(chave_metadados(evento.id_tarefa), metadados)
        except Exception:
            # Não derrubar a assinatura por uma escrita que falhou: o próximo
            # evento da mesma tarefa reescreve o estado, e o sistema converge.
            registrador.exception("falha ao materializar %s", evento.id_tarefa)

    def parar(self) -> None:
        self._parar.set()
        if self._canal is not None:
            try:
                self._canal.close()
            except Exception:  # noqa: BLE001
                pass
