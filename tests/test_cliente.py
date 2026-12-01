"""Fachada do middleware e cliente de linha de comando (requisito A).

O teste mais importante deste arquivo é o primeiro, e ele não exercita
comportamento nenhum: verifica a ASSINATURA do construtor. É ela que prova a
transparência de localização. Prosa de relatório afirmando que "o cliente não
conhece endereços" vale pouco se o construtor aceitar um `--coordenador`.

Os demais cobrem o Foco de Revisão 4: chamar o standby, e atravessar uma
eleição, não podem produzir erro visível à aplicação.
"""

import inspect
import threading
from concurrent import futures

import grpc
import pytest

from conftest import ENDERECO_CONSUL, esperar_ate
from minigrid.api_gerada import minigrid_pb2_grpc
from minigrid.coordenador.eleicao import Eleicao
from minigrid.coordenador.materializador import Materializador
from minigrid.coordenador.servidor import ServicoMiniGrid
from minigrid.middleware.cliente import MiniGridCliente
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import resolver_lider
from minigrid.middleware.interceptadores import InterceptadorServidor, RegistroChamadas
from minigrid.tipos import Afinidade, Estado, ResolucaoFalhou, Runtime, Tarefa

pytestmark = pytest.mark.integracao

CODIGO = "def executar(entrada, estado, salvar):\n    return {'ok': True}"


def tarefa_simples(**extras) -> Tarefa:
    campos = {
        "runtime": Runtime.PYTHON,
        "codigo": CODIGO,
        "ponto_de_entrada": "executar",
        "entrada": {"amostras": 200000, "semente": 7},
        "afinidade": Afinidade.QUALQUER,
    }
    campos.update(extras)
    return Tarefa(**campos)


class _Replica:
    """Uma réplica de coordenador de verdade: eleição real, servidor real."""

    def __init__(self, identidade: str, conexao, armazem):
        self.identidade = identidade
        self._servidor = grpc.server(
            futures.ThreadPoolExecutor(max_workers=4),
            interceptors=[InterceptadorServidor(RegistroChamadas())],
        )
        self.porta = self._servidor.add_insecure_port("127.0.0.1:0")
        self.endereco = f"127.0.0.1:{self.porta}"
        self.eleicao = Eleicao(ClienteConsul(ENDERECO_CONSUL), identidade, self.endereco)
        minigrid_pb2_grpc.add_MiniGridServicer_to_server(
            ServicoMiniGrid(
                ClienteConsul(ENDERECO_CONSUL),
                conexao,
                armazem,
                RegistroChamadas(),
                self.eleicao,
            ),
            self._servidor,
        )

    def iniciar(self):
        self._servidor.start()
        self.eleicao.iniciar()
        return self

    def parar(self):
        try:
            self.eleicao.parar()
        except Exception:  # noqa: BLE001
            pass
        self._servidor.stop(0)


@pytest.fixture
def ambiente(consul, canal, conexao, armazem):
    """Duas réplicas com eleição real, materializador, e nada mais."""
    replicas = [
        _Replica("coord-a", conexao, armazem).iniciar(),
        _Replica("coord-b", conexao, armazem).iniciar(),
    ]
    materializador = Materializador(ClienteConsul(ENDERECO_CONSUL), conexao)
    materializador.iniciar()

    assert esperar_ate(lambda: any(r.eleicao.sou_lider() for r in replicas), limite_s=20), (
        "nenhuma réplica assumiu a liderança"
    )

    # E esperar pela visão do CONSUL, não só pelo flag local.
    #
    # `sou_lider()` é o que a réplica acredita: ela já tem o lock. Mas o
    # código sob teste não pergunta isso a ela — ele pergunta ao Consul, por
    # serviço e tag, e essa visão depende do check de TTL passar e da tag
    # propagar no catálogo. São duas verdades com atrasos diferentes.
    #
    # Esperar na primeira e consultar a segunda é uma corrida, e ela se
    # manifestou: o teste do standby passou 6 de 6 vezes isolado e falhou na
    # suíte completa, em `resolver_lider`, com "nenhum líder". Sob carga o
    # catálogo demora mais. A barreira correta é a MESMA pergunta que o
    # código faz.
    def consul_ve_o_lider() -> bool:
        try:
            return bool(resolver_lider(ClienteConsul(ENDERECO_CONSUL)))
        except ResolucaoFalhou:
            return False

    assert esperar_ate(consul_ve_o_lider, limite_s=20), (
        "a réplica assumiu, mas o Consul não publicou a tag `lider`"
    )

    class Ambiente:
        pass

    a = Ambiente()
    a.consul_endereco = ENDERECO_CONSUL
    a.replicas = replicas
    a.canal = canal

    def lider():
        return next(r for r in replicas if r.eleicao.sou_lider())

    def standby():
        return next(r for r in replicas if not r.eleicao.sou_lider())

    a.lider, a.standby = lider, standby
    yield a

    materializador.parar()
    for r in replicas:
        r.parar()


# --- a assinatura, que é a prova da transparência ------------------------


def test_a_fachada_nao_recebe_endereco_de_coordenador_nem_de_trabalhador():
    assert set(inspect.signature(MiniGridCliente.__init__).parameters) == {
        "self",
        "endereco_consul",
        "tentativas",
    }


def test_o_cliente_de_linha_de_comando_nao_oferece_escolher_no():
    from minigrid.cliente_cli import construir_parser

    ajuda = construir_parser().format_help()
    assert "--coordenador" not in ajuda
    assert "--trabalhador" not in ajuda
    assert "--consul" in ajuda


# --- descoberta e retentativa --------------------------------------------


def test_submeter_resolve_o_lider_sozinho(ambiente):
    cliente = MiniGridCliente(ambiente.consul_endereco)
    assert cliente.submeter(tarefa_simples())


def test_chamada_ao_standby_e_repetida_no_lider_sem_erro(ambiente):
    """Foco de revisão 4: FAILED_PRECONDITION é tratado dentro do middleware."""
    cliente = MiniGridCliente(ambiente.consul_endereco)
    # Aponta o cache do cliente para o standby à força, simulando um líder
    # que trocou depois de o canal ter sido aberto.
    standby = ambiente.standby()
    cliente._canal()  # abre e resolve
    cliente._endereco = standby.endereco
    cliente._canal_grpc = grpc.insecure_channel(standby.endereco)
    cliente._stub = minigrid_pb2_grpc.MiniGridStub(cliente._canal_grpc)

    assert cliente.submeter(tarefa_simples())


def test_cliente_reencontra_o_lider_depois_de_uma_eleicao(ambiente):
    """Foco de revisão 4: trocar de líder não vira erro para a aplicação."""
    cliente = MiniGridCliente(ambiente.consul_endereco, tentativas=8)
    assert cliente.submeter(tarefa_simples())

    antigo = ambiente.lider()
    antigo.eleicao.simular_morte()
    assert esperar_ate(
        lambda: any(r.eleicao.sou_lider() and r is not antigo for r in ambiente.replicas),
        limite_s=45,
    ), "o standby não assumiu"

    # Sem reconfigurar nada: o mesmo objeto de cliente, a mesma chamada.
    assert cliente.submeter(tarefa_simples())


def test_sem_coordenador_nenhum_o_erro_e_do_middleware_e_nao_do_grpc(consul):
    cliente = MiniGridCliente(ENDERECO_CONSUL, tentativas=2)
    with pytest.raises(ResolucaoFalhou):
        cliente.submeter(tarefa_simples())


def test_erro_que_nao_e_de_lideranca_nao_e_retentado(ambiente):
    """Insistir em NOT_FOUND só gastaria o tempo de quem chamou.

    A retentativa existe para troca de líder e indisponibilidade. Um erro que
    diz "esta tarefa não existe" não vai mudar de resposta na quinta tentativa,
    e cada tentativa custa o recuo exponencial inteiro.

    Nota de projeto: INVALID_ARGUMENT é inalcançável pela fachada, porque os
    tipos do domínio impedem runtime e afinidade inválidos antes de a chamada
    sair. Isso é desejável — por isso o teste usa NOT_FOUND, que é alcançável.
    """
    import time

    cliente = MiniGridCliente(ambiente.consul_endereco, tentativas=5)
    inicio = time.monotonic()
    with pytest.raises(ResolucaoFalhou, match="NOT_FOUND"):
        cliente.consultar_estado("tarefa-que-nunca-existiu")
    decorrido = time.monotonic() - inicio
    assert decorrido < 3, f"houve retentativa onde não devia haver ({decorrido:.1f}s)"


# --- o ciclo completo -----------------------------------------------------


def test_consultar_estado_funciona_imediatamente_apos_submeter(ambiente):
    """Sem janela de mentira: se o id foi devolvido, a tarefa existe.

    O estado era gravado só pelo materializador, que é assíncrono, e havia um
    intervalo em que o cliente tinha o identificador na mão e `ConsultarEstado`
    respondia NOT_FOUND. Agora o `Submeter` grava `recebida` de forma síncrona.
    Sem `esperar_ate` de propósito: a consulta tem de funcionar na primeira
    tentativa.
    """
    cliente = MiniGridCliente(ambiente.consul_endereco)
    id_t = cliente.submeter(tarefa_simples())
    assert cliente.consultar_estado(id_t) is Estado.RECEBIDA


def test_acompanhar_termina_quando_a_tarefa_conclui(ambiente):
    from minigrid.middleware import mensageria

    cliente = MiniGridCliente(ambiente.consul_endereco)
    id_t = cliente.submeter(tarefa_simples())

    parar = threading.Event()

    def publicar():
        while not parar.wait(0.2):
            try:
                mensageria.publicar_evento(ambiente.canal, id_t, Estado.CONCLUIDA, {})
            except Exception:  # noqa: BLE001
                return

    threading.Thread(target=publicar, daemon=True).start()
    try:
        estados = [e.estado for e in cliente.acompanhar(id_t)]
    finally:
        parar.set()
    assert estados[-1] is Estado.CONCLUIDA


def test_o_evento_migrada_chega_como_mais_um_evento(ambiente):
    """Transparência de migração: o fluxo não quebra, o id não muda."""
    from minigrid.middleware import mensageria

    cliente = MiniGridCliente(ambiente.consul_endereco)
    id_t = cliente.submeter(tarefa_simples())

    parar = threading.Event()

    def publicar():
        while not parar.wait(0.2):
            try:
                mensageria.publicar_evento(
                    ambiente.canal, id_t, Estado.MIGRADA, {"progresso": "0.30"}
                )
                mensageria.publicar_evento(ambiente.canal, id_t, Estado.CONCLUIDA, {})
            except Exception:  # noqa: BLE001
                return

    threading.Thread(target=publicar, daemon=True).start()
    try:
        eventos = list(cliente.acompanhar(id_t))
    finally:
        parar.set()

    assert all(e.id_tarefa == id_t for e in eventos)
    assert eventos[-1].estado is Estado.CONCLUIDA


def test_as_chamadas_do_cliente_sao_medidas_pelo_interceptador(ambiente):
    cliente = MiniGridCliente(ambiente.consul_endereco)
    cliente.submeter(tarefa_simples())
    assert any(c.metodo.endswith("Submeter") for c in cliente.chamadas.ultimas())


def test_listar_trabalhadores_devolve_objetos_do_dominio(ambiente):
    from minigrid.middleware.descoberta import RegistroTrabalhador

    consul = ClienteConsul(ENDERECO_CONSUL)
    registro = RegistroTrabalhador(
        consul,
        "trab-cli",
        {"arquitetura": "aarch64", "ambiente": "conteiner", "runtimes": ["python"]},
    )
    registro.entrar()
    try:
        cliente = MiniGridCliente(ambiente.consul_endereco)
        assert esperar_ate(
            lambda: any(t.arquitetura == "aarch64" for t in cliente.listar_trabalhadores()),
            limite_s=10,
        )
        t = next(t for t in cliente.listar_trabalhadores() if t.id == "trab-cli")
        assert t.runtimes == ("python",)  # tupla: a dataclass é congelada
    finally:
        registro.sair()
