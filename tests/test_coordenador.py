"""Coordenador gRPC (requisitos A e B).

A operação que mais importa testar aqui é `Submeter`, por ser assíncrona: ela
devolve um identificador ANTES de a tarefa rodar, e precisa garantir que a
tarefa está de fato na fila durável nesse momento. Devolver um id para uma
tarefa que não chegou à fila seria a pior falha possível deste sistema.

E a recusa do não-líder: ela tem de informar PARA ONDE ir, não apenas negar.
É o que permite o SDK do cliente absorver uma troca de líder sem que a
aplicação veja erro.
"""

import json
import threading
from concurrent import futures

import grpc
import pytest

from conftest import ENDERECO_CONSUL, esperar_ate
from minigrid.api_gerada import minigrid_pb2, minigrid_pb2_grpc
from minigrid.coordenador.materializador import Materializador
from minigrid.coordenador.servidor import ServicoMiniGrid, chave_estado, chave_metadados
from minigrid.middleware import mensageria
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import RegistroTrabalhador
from minigrid.middleware.interceptadores import InterceptadorServidor, RegistroChamadas
from minigrid.tipos import Afinidade, Estado, Runtime

pytestmark = pytest.mark.integracao

CODIGO_SIMPLES = "def executar(entrada, estado, salvar):\n    return {'ok': True}"


class _EleicaoFalsa:
    """Dublê da eleição: aqui o que se testa é o servidor, não a disputa.

    A eleição de verdade tem os seus próprios testes, que medem failover. Usar
    a real aqui faria cada teste do coordenador pagar o custo de uma eleição e
    esconderia o que está sendo verificado.
    """

    def __init__(self, lider: bool = True, endereco: str = "coordenador-1:50051"):
        self._lider = lider
        self._endereco = endereco

    def sou_lider(self):
        return self._lider

    def endereco_lider(self):
        return self._endereco


def _subir_coordenador(consul, conexao, armazem, lider=True):
    registro = RegistroChamadas()
    servidor = grpc.server(
        futures.ThreadPoolExecutor(max_workers=4),
        interceptors=[InterceptadorServidor(registro)],
    )
    minigrid_pb2_grpc.add_MiniGridServicer_to_server(
        ServicoMiniGrid(consul, conexao, armazem, registro, _EleicaoFalsa(lider)), servidor
    )
    porta = servidor.add_insecure_port("127.0.0.1:0")
    servidor.start()
    gcanal = grpc.insecure_channel(f"127.0.0.1:{porta}")
    return servidor, gcanal, minigrid_pb2_grpc.MiniGridStub(gcanal), registro


@pytest.fixture
def coordenador(consul, canal, conexao, armazem):
    servidor, gcanal, stub, registro = _subir_coordenador(consul, conexao, armazem)
    materializador = Materializador(ClienteConsul(ENDERECO_CONSUL), conexao)
    materializador.iniciar()

    class Ambiente:
        pass

    a = Ambiente()
    a.stub, a.consul, a.canal, a.armazem, a.registro = stub, consul, canal, armazem, registro
    yield a

    materializador.parar()
    gcanal.close()
    servidor.stop(0)


@pytest.fixture
def coordenador_standby(consul, conexao, armazem):
    servidor, gcanal, stub, _ = _subir_coordenador(consul, conexao, armazem, lider=False)

    class Ambiente:
        pass

    a = Ambiente()
    a.stub = stub
    yield a
    gcanal.close()
    servidor.stop(0)


def pedido_monte_carlo(**extras):
    campos = {
        "runtime": "python",
        "afinidade": "qualquer",
        "codigo": CODIGO_SIMPLES,
        "ponto_de_entrada": "executar",
        "entrada_json": json.dumps({"amostras": 200000, "semente": 7}),
    }
    campos.update(extras)
    return minigrid_pb2.PedidoSubmissao(**campos)


def publicar_ate_entregar(canal, id_tarefa, estados, parar: threading.Event):
    """Publica os eventos em laço até alguém pedir para parar.

    Necessário porque publicação/assinatura é best-effort por definição: um
    evento emitido antes de o assinante estar ligado é perdido, e o servidor
    só assina quando o gRPC começa a executar o handler — depois de o teste
    já ter chamado `Acompanhar`. Publicar uma vez seria uma corrida que passa
    ou falha conforme a carga da máquina.

    Isto não esconde defeito: no sistema real quem publica é o trabalhador, ao
    longo de minutos de execução, e o painel assina antes. A janela só é
    apertada no teste.
    """

    def laco():
        while not parar.wait(0.2):
            for estado in estados:
                try:
                    mensageria.publicar_evento(canal, id_tarefa, estado, {"progresso": "0.50"})
                except Exception:  # noqa: BLE001
                    return

    thread = threading.Thread(target=laco, daemon=True)
    thread.start()
    return thread


def _mensagens_na_fila(canal, runtime=Runtime.PYTHON, afinidade=Afinidade.QUALQUER):
    declaracao = canal.queue_declare(
        mensageria.nome_fila(runtime, afinidade), durable=True, passive=True
    )
    return declaracao.method.message_count


def test_submeter_devolve_id_na_hora_e_enfileira(coordenador):
    id_t = coordenador.stub.Submeter(pedido_monte_carlo()).id_tarefa
    assert id_t
    assert esperar_ate(lambda: _mensagens_na_fila(coordenador.canal) == 1)


def test_submeter_publica_o_estado_recebida(coordenador):
    id_t = coordenador.stub.Submeter(pedido_monte_carlo()).id_tarefa
    assert esperar_ate(
        lambda: (
            (coordenador.consul.kv_ler(f"minigrid/tarefas/{id_t}/estado") or {}).get("estado")
            == "recebida"
        )
    )


def test_submeter_com_afinidade_arm64_vai_para_a_fila_daquele_no(coordenador):
    coordenador.stub.Submeter(pedido_monte_carlo(afinidade="arm64"))
    assert esperar_ate(
        lambda: _mensagens_na_fila(coordenador.canal, afinidade=Afinidade.ARM64) == 1
    )


def test_submeter_com_runtime_invalido_e_recusado(coordenador):
    with pytest.raises(grpc.RpcError) as erro:
        coordenador.stub.Submeter(pedido_monte_carlo(runtime="cobol"))
    assert erro.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_submeter_com_entrada_que_nao_e_json_e_recusado(coordenador):
    with pytest.raises(grpc.RpcError) as erro:
        coordenador.stub.Submeter(pedido_monte_carlo(entrada_json="{isso nao e json"))
    assert erro.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_consultar_estado_de_tarefa_desconhecida_devolve_not_found(coordenador):
    with pytest.raises(grpc.RpcError) as erro:
        coordenador.stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="nao-existe"))
    assert erro.value.code() == grpc.StatusCode.NOT_FOUND


def test_acompanhar_entrega_evento_e_encerra_no_terminal(coordenador):
    id_t = coordenador.stub.Submeter(pedido_monte_carlo()).id_tarefa
    fluxo = coordenador.stub.Acompanhar(minigrid_pb2.Identificador(id_tarefa=id_t))

    parar = threading.Event()
    publicar_ate_entregar(coordenador.canal, id_t, [Estado.EM_EXECUCAO, Estado.CONCLUIDA], parar)
    try:
        estados = [e.estado for e in fluxo]
    finally:
        parar.set()

    # O fluxo encerra no primeiro estado terminal que chega, e é isso que
    # libera o cliente sem ele precisar cancelar a assinatura.
    assert estados[-1] == minigrid_pb2.CONCLUIDA


def test_acompanhar_entrega_em_tempo_real_e_nao_so_no_fim(coordenador):
    """O primeiro evento chega ANTES de o fluxo terminar.

    Este teste existe por causa de um defeito que o interceptador introduziu:
    ele materializava o gerador com `list()` para poder medir a chamada
    inteira, e com isso o cliente só receberia qualquer coisa depois de o
    fluxo acabar — `Acompanhar` deixaria de acompanhar.
    """
    id_t = coordenador.stub.Submeter(pedido_monte_carlo()).id_tarefa
    fluxo = coordenador.stub.Acompanhar(minigrid_pb2.Identificador(id_tarefa=id_t))

    parar = threading.Event()
    publicar_ate_entregar(coordenador.canal, id_t, [Estado.EM_EXECUCAO], parar)
    try:
        primeiro = next(iter(fluxo))
        assert primeiro.estado == minigrid_pb2.EM_EXECUCAO
    finally:
        parar.set()
        fluxo.cancel()


def test_acompanhar_de_tarefa_ja_concluida_devolve_o_estado_e_encerra(coordenador):
    """Quem chega depois do fim não pode ficar esperando um evento que passou."""
    id_t = coordenador.stub.Submeter(pedido_monte_carlo()).id_tarefa
    mensageria.publicar_evento(coordenador.canal, id_t, Estado.CONCLUIDA, {})
    assert esperar_ate(
        lambda: (
            (coordenador.consul.kv_ler(f"minigrid/tarefas/{id_t}/estado") or {}).get("estado")
            == "concluida"
        )
    )
    eventos = list(coordenador.stub.Acompanhar(minigrid_pb2.Identificador(id_tarefa=id_t)))
    assert len(eventos) == 1 and eventos[0].estado == minigrid_pb2.CONCLUIDA


def test_coordenador_nao_lider_recusa_indicando_quem_e(coordenador_standby):
    with pytest.raises(grpc.RpcError) as erro:
        coordenador_standby.stub.Submeter(pedido_monte_carlo())
    assert erro.value.code() == grpc.StatusCode.FAILED_PRECONDITION
    assert "50051" in erro.value.details()


def test_listar_trabalhadores_vem_do_servico_de_nomes(coordenador):
    registro = RegistroTrabalhador(
        coordenador.consul,
        "trab-x",
        {"arquitetura": "aarch64", "ambiente": "conteiner", "runtimes": ["python", "legado"]},
    )
    registro.entrar()
    try:
        assert esperar_ate(
            lambda: (
                "aarch64"
                in [
                    t.arquitetura
                    for t in coordenador.stub.ListarTrabalhadores(
                        minigrid_pb2.Vazio()
                    ).trabalhadores
                ]
            )
        )
        trabalhador = next(
            t
            for t in coordenador.stub.ListarTrabalhadores(minigrid_pb2.Vazio()).trabalhadores
            if t.id == "trab-x"
        )
        # A conversão da fronteira: `Meta` do Consul é string, o proto é lista.
        assert list(trabalhador.runtimes) == ["python", "legado"]
    finally:
        registro.sair()


def test_obter_resultado_le_do_armazem_de_blobs(coordenador):
    uri = coordenador.armazem.gravar("resultados/t7", b"conteudo", "text/plain")
    coordenador.consul.kv_escrever(chave_metadados("t7"), {"uri_resultado": uri})
    assert (
        coordenador.stub.ObterResultado(minigrid_pb2.Identificador(id_tarefa="t7")).conteudo
        == b"conteudo"
    )


def test_obter_resultado_de_tarefa_sem_resultado_devolve_not_found(coordenador):
    coordenador.consul.kv_escrever(chave_metadados("t8"), {"id_tarefa": "t8"})
    resposta = coordenador.stub.ObterResultado(minigrid_pb2.Identificador(id_tarefa="t8"))
    assert resposta.conteudo == b""


def test_toda_chamada_passa_pelo_interceptador(coordenador):
    """Fecha o requisito A: o interceptador está na fronteira real, não no teste."""
    coordenador.stub.Submeter(pedido_monte_carlo())
    with pytest.raises(grpc.RpcError):
        coordenador.stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="nada"))
    metodos = [r.metodo for r in coordenador.registro.ultimas()]
    assert any(m.endswith("Submeter") for m in metodos)
    assert any(m.endswith("ConsultarEstado") for m in metodos)
    assert any(r.codigo == "NOT_FOUND" for r in coordenador.registro.ultimas())


def test_submeter_grava_recebida_antes_de_publicar(coordenador, monkeypatch):
    """A ordem aqui decide se uma tarefa pode ficar `recebida` para sempre.

    Publicar ANTES de gravar o estado abre uma janela: um trabalhador ocioso
    consome a mensagem, executa uma tarefa curta e publica `concluida`; o
    materializador grava `concluida` no KV; e só então a thread do `Submeter`
    chega na sua escrita e põe `recebida` POR CIMA. Como não há mais evento
    nenhum depois, a tarefa fica `recebida` eternamente: `ConsultarEstado`
    mente e `Acompanhar` pendura esperando um fim que já passou.

    O teste prende a ordem: quando a publicação acontece, o estado já tem de
    estar no KV.
    """
    from minigrid.middleware import mensageria as mod_mensageria

    estado_no_momento_da_publicacao = {}
    publicar_real = mod_mensageria.publicar_tarefa

    def publicar_espiao(canal, descritor):
        registro = coordenador.consul.kv_ler(chave_estado(descritor.id_tarefa))
        estado_no_momento_da_publicacao["valor"] = registro
        return publicar_real(canal, descritor)

    monkeypatch.setattr("minigrid.coordenador.servidor.mensageria.publicar_tarefa", publicar_espiao)

    coordenador.stub.Submeter(
        minigrid_pb2.PedidoSubmissao(
            runtime="python", afinidade="qualquer", codigo="x = 1", entrada_json="{}"
        )
    )

    registro = estado_no_momento_da_publicacao["valor"]
    assert isinstance(registro, dict), (
        "a tarefa foi publicada na fila antes de o estado existir no KV: "
        "um trabalhador rápido pode concluí-la e ter `concluida` sobrescrito por `recebida`"
    )
    assert registro["estado"] == Estado.RECEBIDA.value
