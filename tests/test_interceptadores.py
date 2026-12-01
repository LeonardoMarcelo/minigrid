"""Interceptador de chamadas do middleware (requisito A).

O enunciado pede "pelo menos um interceptador, que capture todas as chamadas
para registrar tempo de resposta e origem". Duas palavras importam: TODAS, e
ORIGEM.

TODAS significa que não dá para instrumentar método por método — a captura tem
de estar na fronteira, de modo que um método novo seja interceptado sem
ninguém lembrar de instrumentá-lo. É por isso que isto é um interceptador gRPC
e não um decorador aplicado à mão.

E a chamada que FALHA também é chamada. Um interceptador que só registra
sucesso mediria o sistema quando ele está bem, que é justamente quando ninguém
precisa de medição.
"""

import grpc
import pytest

from minigrid.api_gerada import minigrid_pb2, minigrid_pb2_grpc
from minigrid.middleware.interceptadores import (
    InterceptadorCliente,
    InterceptadorServidor,
    RegistroChamada,
    RegistroChamadas,
)


class _ServicoFalso(minigrid_pb2_grpc.MiniGridServicer):
    """Servidor mínimo com os três comportamentos que interessam medir."""

    def ConsultarEstado(self, pedido, contexto):
        if pedido.id_tarefa == "lento":
            import time

            time.sleep(0.12)
        return minigrid_pb2.EstadoTarefa(id_tarefa=pedido.id_tarefa, estado=minigrid_pb2.CONCLUIDA)

    def ObterResultado(self, pedido, contexto):
        contexto.abort(grpc.StatusCode.NOT_FOUND, f"tarefa {pedido.id_tarefa} não existe")

    def Acompanhar(self, pedido, contexto):
        yield minigrid_pb2.EventoTarefa(id_tarefa=pedido.id_tarefa, estado=minigrid_pb2.CONCLUIDA)


@pytest.fixture
def servidor_de_teste():
    from concurrent import futures

    registro = RegistroChamadas()
    servidor = grpc.server(
        futures.ThreadPoolExecutor(max_workers=2),
        interceptors=[InterceptadorServidor(registro)],
    )
    minigrid_pb2_grpc.add_MiniGridServicer_to_server(_ServicoFalso(), servidor)
    porta = servidor.add_insecure_port("127.0.0.1:0")
    servidor.start()

    canal = grpc.insecure_channel(f"127.0.0.1:{porta}")

    class Ambiente:
        pass

    ambiente = Ambiente()
    ambiente.registro = registro
    ambiente.stub = minigrid_pb2_grpc.MiniGridStub(canal)
    ambiente.endereco = f"127.0.0.1:{porta}"
    yield ambiente

    canal.close()
    servidor.stop(0)


def chamada(**extras) -> RegistroChamada:
    campos = {
        "metodo": "/minigrid.MiniGrid/Submeter",
        "origem": "ipv4:127.0.0.1:1234",
        "instante": "2026-11-28T00:00:00Z",
        "duracao_ms": 1.0,
        "codigo": "OK",
        "id_tarefa": None,
    }
    campos.update(extras)
    return RegistroChamada(**campos)


def test_toda_chamada_bem_sucedida_e_registrada(servidor_de_teste):
    servidor_de_teste.stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="t1"))
    r = servidor_de_teste.registro.ultimas()[-1]
    assert r.metodo.endswith("ConsultarEstado") and r.codigo == "OK"


def test_o_registro_guarda_a_origem_da_chamada(servidor_de_teste):
    servidor_de_teste.stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="t1"))
    assert "ipv" in servidor_de_teste.registro.ultimas()[-1].origem


def test_o_registro_guarda_o_tempo_de_resposta(servidor_de_teste):
    servidor_de_teste.stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="lento"))
    assert servidor_de_teste.registro.ultimas()[-1].duracao_ms >= 100


def test_chamada_que_falha_tambem_e_registrada_com_o_codigo(servidor_de_teste):
    """Uma chamada que falha é uma chamada. Medir só sucesso é não medir."""
    with pytest.raises(grpc.RpcError):
        servidor_de_teste.stub.ObterResultado(minigrid_pb2.Identificador(id_tarefa="xx"))
    assert servidor_de_teste.registro.ultimas()[-1].codigo == "NOT_FOUND"


def test_o_registro_extrai_o_id_da_tarefa_quando_o_pedido_tem_um(servidor_de_teste):
    servidor_de_teste.stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="t42"))
    assert servidor_de_teste.registro.ultimas()[-1].id_tarefa == "t42"


def test_chamada_de_fluxo_tambem_e_registrada(servidor_de_teste):
    """`Acompanhar` é server-streaming; o interceptador não pode ignorá-la."""
    list(servidor_de_teste.stub.Acompanhar(minigrid_pb2.Identificador(id_tarefa="t7")))
    metodos = [r.metodo for r in servidor_de_teste.registro.ultimas()]
    assert any(m.endswith("Acompanhar") for m in metodos)


def test_o_registro_descarta_os_mais_antigos_ao_encher():
    """Memória limitada: um painel aberto por horas não pode crescer sem fim."""
    reg = RegistroChamadas(capacidade=3)
    for i in range(5):
        reg.adicionar(chamada(metodo=str(i)))
    assert [c.metodo for c in reg.ultimas()] == ["2", "3", "4"]


def test_ultimas_devolve_do_mais_antigo_para_o_mais_novo():
    reg = RegistroChamadas()
    for i in range(3):
        reg.adicionar(chamada(metodo=str(i)))
    assert [c.metodo for c in reg.ultimas()] == ["0", "1", "2"]


def test_ultimas_respeita_o_limite_pedido():
    reg = RegistroChamadas()
    for i in range(10):
        reg.adicionar(chamada(metodo=str(i)))
    assert [c.metodo for c in reg.ultimas(2)] == ["8", "9"]


def test_interceptador_de_cliente_mede_do_lado_de_quem_chama(servidor_de_teste):
    """Os dois lados medem, e os números são diferentes de propósito.

    O servidor mede o processamento; o cliente mede processamento MAIS rede.
    A diferença entre os dois é o custo da distribuição, que é exatamente o
    que um relatório de sistemas distribuídos quer poder mostrar.
    """
    registro_cliente = RegistroChamadas()
    canal = grpc.intercept_channel(
        grpc.insecure_channel(servidor_de_teste.endereco),
        InterceptadorCliente(registro_cliente),
    )
    stub = minigrid_pb2_grpc.MiniGridStub(canal)
    stub.ConsultarEstado(minigrid_pb2.Identificador(id_tarefa="t1"))

    assert len(registro_cliente.ultimas()) == 1
    do_cliente = registro_cliente.ultimas()[-1]
    do_servidor = servidor_de_teste.registro.ultimas()[-1]
    assert do_cliente.metodo.endswith("ConsultarEstado")
    assert do_cliente.duracao_ms >= do_servidor.duracao_ms
    canal.close()


def test_registro_e_seguro_entre_threads():
    """O interceptador roda em pool de threads; o registro não pode corromper."""
    import threading

    reg = RegistroChamadas(capacidade=500)

    def escrever():
        for i in range(100):
            reg.adicionar(chamada(metodo=str(i)))

    threads = [threading.Thread(target=escrever) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(reg.ultimas(500)) == 400


def test_interceptador_de_cliente_nao_consome_o_fluxo_antes_de_entregar():
    """O lado CLIENTE também não pode materializar um server-streaming.

    O interceptador de servidor já tinha essa correção; o de cliente ficou com
    o `list()` original. Como é o de cliente que a fachada instala, o efeito
    era o pior possível: `acompanhar` não imprimia NADA até a tarefa terminar,
    e o `migrada` só aparecia depois do fim — anulando as cenas de progresso ao
    vivo e de migração da demonstração.
    """
    registro = RegistroChamadas()
    interceptador = InterceptadorCliente(registro)
    puxados: list[int] = []

    def continuation(_detalhes, _pedido):
        def gerar():
            for i in range(3):
                puxados.append(i)
                yield i

        return gerar()

    class _Detalhes:
        method = "/minigrid.MiniGrid/Acompanhar"

    fluxo = interceptador.intercept_unary_stream(
        continuation, _Detalhes(), minigrid_pb2.Identificador(id_tarefa="t1")
    )
    assert puxados == [], "o interceptador consumiu o fluxo inteiro antes de devolvê-lo"
    assert next(iter(fluxo)) == 0
    assert puxados == [0], "cada item tem de ser repassado na hora, um a um"


def test_interceptador_de_cliente_registra_o_fluxo_ao_terminar():
    """Medir sem materializar: o registro acontece ao FIM do fluxo."""
    registro = RegistroChamadas()
    interceptador = InterceptadorCliente(registro)

    def continuation(_detalhes, _pedido):
        return iter([1, 2])

    class _Detalhes:
        method = "/minigrid.MiniGrid/Acompanhar"

    fluxo = interceptador.intercept_unary_stream(
        continuation, _Detalhes(), minigrid_pb2.Identificador(id_tarefa="t2")
    )
    assert list(registro.ultimas()) == [], "não registra antes de o fluxo acabar"
    assert list(fluxo) == [1, 2]
    ultimas = list(registro.ultimas())
    assert len(ultimas) == 1
    assert ultimas[0].metodo.endswith("Acompanhar")
    assert ultimas[0].id_tarefa == "t2"
