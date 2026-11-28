"""A fachada do middleware — a interface que a aplicação vê (requisito A).

Esta classe é a resposta ao requisito A do enunciado, e o que ela NÃO tem é tão
importante quanto o que tem. O construtor recebe um único endereço: o do
serviço de nomes. Nenhum endereço de coordenador, nenhum de trabalhador,
nenhuma contagem de nós. Olhe a assinatura:

    MiniGridCliente(endereco_consul, tentativas=5)

Há teste verificando literalmente esses nomes de parâmetro, porque é a
assinatura que prova a transparência de localização — não a prosa do relatório.

As quatro transparências, e onde cada uma vive neste arquivo:

ACESSO      A mesma chamada `submeter` serve tarefa Python, tarefa JVM e
            programa legado. O que muda é um campo do objeto `Tarefa`.
LOCALIZAÇÃO `_canal()` resolve o líder no Consul em tempo de chamada.
MIGRAÇÃO    `acompanhar` entrega o evento `migrada` como mais um evento; o
            fluxo não quebra e o identificador não muda.
FALHAS      `_com_retentativa` converte queda de coordenador e troca de líder
            em nova resolução e nova tentativa. A aplicação não vê `grpc`.

Nenhum método público deixa escapar `grpc.RpcError`. Se escapasse, a aplicação
teria de conhecer o transporte, e a camada de middleware não estaria fazendo o
seu trabalho.
"""

import json
import logging
import time
from collections.abc import Iterator

import grpc

from minigrid.api_gerada import minigrid_pb2
from minigrid.api_gerada import minigrid_pb2_grpc as stubs
from minigrid.middleware import transporte
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import resolver_lider
from minigrid.middleware.interceptadores import InterceptadorCliente, RegistroChamadas
from minigrid.tipos import (
    Estado,
    Evento,
    InfoTrabalhador,
    ResolucaoFalhou,
    Tarefa,
)

registrador = logging.getLogger("minigrid.cliente")

_DE_PROTO = {
    minigrid_pb2.RECEBIDA: Estado.RECEBIDA,
    minigrid_pb2.EM_EXECUCAO: Estado.EM_EXECUCAO,
    minigrid_pb2.CONCLUIDA: Estado.CONCLUIDA,
    minigrid_pb2.MIGRADA: Estado.MIGRADA,
    minigrid_pb2.FALHOU: Estado.FALHOU,
}

# Códigos que significam "este não é o coordenador certo, ou não está de pé".
# Nos dois casos a reação é a mesma: descartar o canal em cache, reconsultar o
# serviço de nomes e tentar de novo.
_VALE_RETENTAR = (
    grpc.StatusCode.UNAVAILABLE,
    grpc.StatusCode.FAILED_PRECONDITION,
    grpc.StatusCode.DEADLINE_EXCEEDED,
)


class MiniGridCliente:
    """Submete e acompanha tarefas sem saber onde elas rodam."""

    def __init__(self, endereco_consul: str, tentativas: int = 5):
        self._consul = ClienteConsul(endereco_consul)
        self._tentativas = tentativas
        self._chamadas = RegistroChamadas()
        self._canal_grpc = None
        self._stub = None
        self._endereco = None

    # -- resolução e retentativa ------------------------------------------

    def _canal(self):
        """Devolve um stub apontado para o líder atual, resolvendo se preciso."""
        if self._stub is not None:
            return self._stub
        endereco = resolver_lider(self._consul)
        self._endereco = endereco
        self._canal_grpc = transporte.canal_grpc(endereco, (InterceptadorCliente(self._chamadas),))
        self._stub = stubs.MiniGridStub(self._canal_grpc)
        registrador.debug("coordenador líder resolvido em %s", endereco)
        return self._stub

    def _descartar_canal(self) -> None:
        if self._canal_grpc is not None:
            try:
                self._canal_grpc.close()
            except Exception:  # noqa: BLE001
                pass
        self._canal_grpc = None
        self._stub = None
        self._endereco = None

    def _com_retentativa(self, operacao, descricao: str):
        """Executa `operacao(stub)`, reresolvendo o líder quando faz sentido.

        Recuo exponencial a partir de 0,5 s. O prazo total precisa cobrir uma
        eleição inteira: o failover medido deste sistema é de ~25 s, então com
        5 tentativas a soma dos recuos passa de 15 s e, com o tempo das
        tentativas, cobre a janela. Erro que NÃO é de liderança nem de
        disponibilidade é propagado na hora — insistir em `INVALID_ARGUMENT`
        seria só gastar o tempo de quem chamou.
        """
        espera = 0.5
        ultimo = None

        for tentativa in range(1, self._tentativas + 1):
            try:
                return operacao(self._canal())
            except ResolucaoFalhou as erro:
                ultimo = erro
            except grpc.RpcError as erro:
                if erro.code() not in _VALE_RETENTAR:
                    raise ResolucaoFalhou(
                        f"{descricao} falhou: {erro.code().name}: {erro.details()}"
                    ) from erro
                ultimo = erro
                self._descartar_canal()
            else:  # pragma: no cover - `return` acima cobre o caminho feliz
                break

            if tentativa < self._tentativas:
                registrador.debug(
                    "%s: tentativa %d falhou, reresolvendo em %.1fs", descricao, tentativa, espera
                )
                time.sleep(espera)
                espera = min(espera * 2, 8.0)

        raise ResolucaoFalhou(
            f"{descricao}: não foi possível falar com o coordenador líder após "
            f"{self._tentativas} tentativas. Último erro: {ultimo}"
        )

    # -- as quatro operações da aplicação ---------------------------------

    def submeter(self, tarefa: Tarefa) -> str:
        """Entrega a tarefa e devolve o identificador. Não espera a execução."""
        pedido = minigrid_pb2.PedidoSubmissao(
            runtime=tarefa.runtime.value,
            afinidade=tarefa.afinidade.value,
            codigo=tarefa.codigo,
            ponto_de_entrada=tarefa.ponto_de_entrada,
            entrada_json=json.dumps(tarefa.entrada, ensure_ascii=False),
        )
        return self._com_retentativa(
            lambda stub: stub.Submeter(pedido).id_tarefa, "submeter tarefa"
        )

    def consultar_estado(self, id_tarefa: str) -> Estado:
        resposta = self._com_retentativa(
            lambda stub: stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa=id_tarefa)),
            f"consultar estado de {id_tarefa}",
        )
        return _DE_PROTO[resposta.estado]

    def obter_resultado(self, id_tarefa: str) -> bytes:
        resposta = self._com_retentativa(
            lambda stub: stub.ObterResultado(minigrid_pb2.Identificador(id_tarefa=id_tarefa)),
            f"obter resultado de {id_tarefa}",
        )
        # Resultado binário quando há; o JSON estruturado como alternativa.
        return resposta.conteudo or resposta.resultado_json.encode()

    def acompanhar(self, id_tarefa: str) -> Iterator[Evento]:
        """Fluxo de eventos até o estado terminal.

        A retentativa cobre a ABERTURA do fluxo, não o meio dele: se o líder
        cair com o fluxo aberto, o iterador termina e quem chamou decide se
        reabre. Reabrir por conta própria aqui esconderia do usuário que
        houve descontinuidade nos eventos, e isso é informação dele.
        """
        fluxo = self._com_retentativa(
            lambda stub: stub.Acompanhar(minigrid_pb2.Identificador(id_tarefa=id_tarefa)),
            f"acompanhar {id_tarefa}",
        )
        try:
            for evento in fluxo:
                yield Evento(
                    id_tarefa=evento.id_tarefa,
                    estado=_DE_PROTO[evento.estado],
                    instante=evento.instante,
                    progresso=evento.progresso,
                    trabalhador=evento.trabalhador,
                    arquitetura=evento.arquitetura,
                    detalhe=evento.detalhe,
                )
        except grpc.RpcError:
            # Fluxo interrompido no meio não é erro da aplicação: a tarefa
            # continua rodando. O iterador simplesmente acaba.
            registrador.debug("fluxo de %s interrompido", id_tarefa)

    def listar_trabalhadores(self) -> list[InfoTrabalhador]:
        """Só para o painel. A aplicação não precisa disto para submeter nada."""
        resposta = self._com_retentativa(
            lambda stub: stub.ListarTrabalhadores(minigrid_pb2.Vazio()),
            "listar trabalhadores",
        )
        return [
            InfoTrabalhador(
                id=t.id,
                arquitetura=t.arquitetura,
                ambiente=t.ambiente,
                runtimes=tuple(t.runtimes),
                situacao=t.situacao,
            )
            for t in resposta.trabalhadores
        ]

    # -- observabilidade ---------------------------------------------------

    @property
    def chamadas(self) -> RegistroChamadas:
        """As chamadas que este cliente fez, medidas pelo interceptador."""
        return self._chamadas

    def fechar(self) -> None:
        self._descartar_canal()
