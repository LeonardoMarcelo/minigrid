"""Contrato gRPC entre a aplicação cliente e o coordenador (requisito B).

O teste que mais importa aqui é o que compara o enum do protobuf com o enum do
domínio. Os dois existem porque um atravessa a rede e o outro vive em memória,
e nada no compilador impede que divirjam — foi para isso que este teste existe.
"""

import grpc

from minigrid.api_gerada import minigrid_pb2, minigrid_pb2_grpc
from minigrid.tipos import Estado


def test_servico_expoe_as_cinco_operacoes():
    canal = grpc.insecure_channel("localhost:1")  # não conecta; só inspeciona o stub
    nomes = {m for m in dir(minigrid_pb2_grpc.MiniGridStub(canal)) if m[0].isupper()}
    assert {
        "Submeter",
        "ConsultarEstado",
        "ObterResultado",
        "Acompanhar",
        "ListarTrabalhadores",
    } <= nomes


def test_enum_do_proto_bate_com_os_estados_do_dominio():
    do_proto = {n.lower() for n in minigrid_pb2.Estado.keys()}
    assert do_proto == {e.value for e in Estado}


def test_acompanhar_e_server_streaming():
    # O servicer base declara o método; o stub o expõe como chamada de fluxo.
    assert minigrid_pb2_grpc.MiniGridServicer.Acompanhar
    canal = grpc.insecure_channel("localhost:1")
    assert isinstance(
        minigrid_pb2_grpc.MiniGridStub(canal).Acompanhar, grpc.UnaryStreamMultiCallable
    )


def test_submeter_e_unaria_porque_devolve_o_id_na_hora():
    canal = grpc.insecure_channel("localhost:1")
    assert isinstance(minigrid_pb2_grpc.MiniGridStub(canal).Submeter, grpc.UnaryUnaryMultiCallable)


def test_resultado_carrega_bytes_para_resultado_binario():
    # O resultado de uma conversão de imagem é binário; se este campo fosse
    # string, o protobuf recusaria os bytes de um PNG.
    r = minigrid_pb2.ResultadoTarefa(id_tarefa="t1", conteudo=b"\x89PNG", tipo_conteudo="image/png")
    assert r.conteudo == b"\x89PNG"


def test_trabalhador_carrega_varios_runtimes():
    t = minigrid_pb2.Trabalhador(id="trab-1", arquitetura="aarch64", runtimes=["python", "legado"])
    assert list(t.runtimes) == ["python", "legado"]
