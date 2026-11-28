"""Vigia de tarefas órfãs — o terceiro caminho da migração (requisito E).

Quando um trabalhador morre ABRUPTAMENTE, duas coisas acontecem sozinhas: o
RabbitMQ reenfileira a mensagem não confirmada (porque o canal caiu), e o
Consul remove o trabalhador do catálogo (porque as batidas pararam). Isso
basta para a tarefa ser reexecutada.

O que NÃO acontece sozinho é o estado contar a verdade. A tarefa fica marcada
`em_execucao` apontando para um trabalhador que já não existe, e o painel
mostra uma execução fantasma. Este vigia é quem publica o `migrada` nesse
caso, fechando a diferença entre "a tarefa foi reentregue" e "alguém sabe que
ela foi reentregue".

Roda só no líder. Duas réplicas publicando `migrada` para a mesma tarefa
duplicariam eventos sem nenhum ganho.
"""

import logging
import threading

from minigrid.middleware import mensageria
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import NOME_SERVICO_TRABALHADOR
from minigrid.tipos import Estado

registrador = logging.getLogger("minigrid.vigia")

PREFIXO_TAREFAS = "minigrid/tarefas/"


class VigiaDeTarefas:
    """Marca como migrada toda tarefa em execução cujo trabalhador desapareceu."""

    def __init__(
        self,
        consul: ClienteConsul,
        canal,
        eleicao,
        intervalo_s: float = 10.0,
    ):
        self._consul = consul
        self._canal = canal
        self._eleicao = eleicao
        self._intervalo = intervalo_s
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None

    def iniciar(self) -> None:
        """Começa a vigiar. Chamado pelo gancho `ao_assumir` da eleição."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._vigiar, name="vigia", daemon=True)
        self._thread.start()

    def parar(self) -> None:
        self._parar.set()

    def _trabalhadores_vivos(self) -> set[str]:
        return {
            instancia["Service"]["ID"]
            for instancia in self._consul.servicos_saudaveis(NOME_SERVICO_TRABALHADOR)
        }

    def varrer(self) -> list[str]:
        """Uma passada. Devolve os ids marcados como migrados.

        Separado do laço para o teste poder exercitar a lógica sem esperar o
        intervalo, e para o `demo.sh` poder forçar uma varredura na gravação.
        """
        if not self._eleicao.sou_lider():
            return []

        vivos = self._trabalhadores_vivos()
        marcados = []

        for chave in self._consul.kv_listar(PREFIXO_TAREFAS):
            if not chave.endswith("/estado"):
                continue
            registro = self._consul.kv_ler(chave)
            if not isinstance(registro, dict):
                continue
            if registro.get("estado") != Estado.EM_EXECUCAO.value:
                continue

            trabalhador = registro.get("trabalhador") or ""
            if trabalhador and trabalhador in vivos:
                continue

            id_tarefa = chave[len(PREFIXO_TAREFAS) :].removesuffix("/estado")
            mensageria.publicar_evento(
                self._canal,
                id_tarefa,
                Estado.MIGRADA,
                {
                    "progresso": registro.get("progresso", 0.0),
                    "trabalhador": trabalhador,
                    "arquitetura": registro.get("arquitetura", ""),
                    "detalhe": f"trabalhador {trabalhador or 'desconhecido'} desapareceu",
                },
            )
            marcados.append(id_tarefa)
            registrador.info("tarefa %s marcada migrada: trabalhador sumiu", id_tarefa)

        return marcados

    def _vigiar(self) -> None:
        while not self._parar.wait(self._intervalo):
            try:
                self.varrer()
            except Exception:
                registrador.exception("falha na varredura do vigia")
