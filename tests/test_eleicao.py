"""Eleição automática de líder entre as réplicas do coordenador (requisito F).

O enunciado pede "pelo menos duas réplicas, com eleição automática de um novo
líder em caso de falha". Automática é a palavra que carrega o peso: ninguém
reconfigura nada, ninguém roda um comando, e o líder morto não precisa avisar
que morreu — e um líder que morre abruptamente não teria como avisar.

O mecanismo é uma sessão do Consul com TTL. Enquanto o líder renova, ele
detém o lock. Quando para de renovar — porque morreu —, a sessão expira e o
Consul libera o lock sozinho. O standby, parado em uma consulta bloqueante,
acorda e toma.

O teste que mais importa aqui é `test_standby_assume_quando_o_lider_cai`, e ele
mede o TEMPO: o enunciado não dá prazo, mas um failover que levasse minutos
não seria utilizável, e o relatório precisa declarar um número verificado em
vez de uma estimativa.
"""

import time

import pytest

from conftest import ENDERECO_CONSUL, esperar_ate
from minigrid.coordenador.eleicao import Eleicao
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import resolver_lider

pytestmark = pytest.mark.integracao


@pytest.fixture
def fabrica_eleicao(consul):
    """Cria eleições com cliente Consul próprio e garante encerramento."""
    criadas = []

    def criar(identidade: str, endereco: str, **extras) -> Eleicao:
        # Cliente próprio por réplica: duas réplicas de verdade não compartilham
        # conexão, e compartilhar aqui esconderia problemas de concorrência.
        eleicao = Eleicao(ClienteConsul(ENDERECO_CONSUL), identidade, endereco, **extras)
        criadas.append(eleicao)
        return eleicao

    yield criar

    for eleicao in criadas:
        try:
            eleicao.parar()
        except Exception:  # noqa: BLE001
            pass


def test_um_dos_dois_assume_e_o_outro_nao(fabrica_eleicao):
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    b = fabrica_eleicao("c2", "10.0.0.2:50051")
    a.iniciar()
    b.iniciar()
    assert esperar_ate(lambda: [a.sou_lider(), b.sou_lider()].count(True) == 1, limite_s=15)


def test_o_lider_grava_o_proprio_endereco_na_chave(fabrica_eleicao, consul):
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    a.iniciar()
    assert esperar_ate(a.sou_lider, limite_s=15)
    assert esperar_ate(
        lambda: (consul.kv_ler("minigrid/lider/endereco") or {}).get("endereco") == "10.0.0.1:50051"
    )


def test_o_lider_ganha_a_tag_lider_no_registro(fabrica_eleicao, consul):
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    a.iniciar()
    assert esperar_ate(a.sou_lider, limite_s=15)
    assert esperar_ate(lambda: len(consul.servicos_saudaveis("coordenador", tag="lider")) == 1)


def test_o_lider_e_encontravel_pelo_cliente(fabrica_eleicao):
    """Fecha o laço: eleger não serve de nada se o cliente não acha o eleito.

    É aqui que a armadilha descoberta na Tarefa 7 seria pega — uma eleição que
    só manipulasse a tag, sem bater no check, passaria nos testes acima e
    falharia neste.
    """
    a = fabrica_eleicao("c1", "127.0.0.1:50051")
    a.iniciar()
    assert esperar_ate(a.sou_lider, limite_s=15)
    assert esperar_ate(lambda: _resolver_ou_nada() == "127.0.0.1:50051")


def _resolver_ou_nada():
    from minigrid.tipos import ResolucaoFalhou

    try:
        return resolver_lider(ClienteConsul(ENDERECO_CONSUL))
    except ResolucaoFalhou:
        return None


def test_standby_nao_assume_enquanto_o_lider_esta_vivo(fabrica_eleicao):
    a = fabrica_eleicao("c1", "10.0.0.1:50051", ttl="10s")
    b = fabrica_eleicao("c2", "10.0.0.2:50051", ttl="10s")
    a.iniciar()
    b.iniciar()
    assert esperar_ate(lambda: a.sou_lider() or b.sou_lider(), limite_s=15)

    lider, standby = (a, b) if a.sou_lider() else (b, a)
    time.sleep(12)  # mais que um TTL: o líder renovou e continua líder
    assert lider.sou_lider() and not standby.sou_lider()


def test_standby_assume_quando_o_lider_cai(fabrica_eleicao):
    """O número que vai para o relatório sai deste teste."""
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    b = fabrica_eleicao("c2", "10.0.0.2:50051")
    a.iniciar()
    b.iniciar()
    assert esperar_ate(lambda: a.sou_lider() or b.sou_lider(), limite_s=15)

    lider, standby = (a, b) if a.sou_lider() else (b, a)
    lider.simular_morte()  # para de renovar a sessão, sem liberar o lock

    inicio = time.monotonic()
    assert esperar_ate(standby.sou_lider, limite_s=60), "o standby não assumiu"
    decorrido = time.monotonic() - inicio

    # O limite vem de medição, não de palpite: o Consul aplica até 2x o TTL
    # antes de invalidar a sessão, e só então conta o LockDelay. Com TTL de
    # 10s e LockDelay de 2s, o esperado é ~22s. 30s dá folga para máquina
    # carregada sem deixar passar uma regressão de verdade.
    assert decorrido <= 30, f"failover levou {decorrido:.1f}s, acima do esperado (~22s)"
    print(f"\nfailover medido: {decorrido:.1f}s (TTL 10s, LockDelay 2s)")


def test_o_novo_lider_reescreve_o_endereco(fabrica_eleicao, consul):
    """O cliente precisa achar o NOVO líder, não o endereço do morto."""
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    b = fabrica_eleicao("c2", "10.0.0.2:50051")
    a.iniciar()
    b.iniciar()
    assert esperar_ate(lambda: a.sou_lider() or b.sou_lider(), limite_s=15)

    lider, standby = (a, b) if a.sou_lider() else (b, a)
    lider.simular_morte()
    assert esperar_ate(standby.sou_lider, limite_s=40)
    assert esperar_ate(
        lambda: (consul.kv_ler("minigrid/lider/endereco") or {}).get("endereco") == standby.endereco
    )


def test_quem_perde_a_lideranca_chama_o_gancho(fabrica_eleicao):
    """O gancho é como o coordenador para de escalonar ao deixar de ser líder."""
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    perdas = []
    a.ao_perder = lambda: perdas.append(1)
    a.iniciar()
    assert esperar_ate(a.sou_lider, limite_s=15)
    a.parar()
    assert perdas == [1]


def test_quem_assume_chama_o_gancho(fabrica_eleicao):
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    assumidas = []
    a.ao_assumir = lambda: assumidas.append(1)
    a.iniciar()
    assert esperar_ate(lambda: assumidas == [1], limite_s=15)


def test_endereco_lider_e_visivel_tambem_para_quem_nao_e_lider(fabrica_eleicao):
    """O standby precisa saber para onde redirecionar quem o chamou por engano."""
    a = fabrica_eleicao("c1", "10.0.0.1:50051")
    b = fabrica_eleicao("c2", "10.0.0.2:50051")
    a.iniciar()
    b.iniciar()
    assert esperar_ate(lambda: a.sou_lider() or b.sou_lider(), limite_s=15)
    lider, standby = (a, b) if a.sou_lider() else (b, a)
    assert esperar_ate(lambda: standby.endereco_lider() == lider.endereco, limite_s=15)


def test_lider_que_para_libera_para_o_standby_sem_esperar_ttl(fabrica_eleicao):
    """Desligamento ordenado é rápido; só a morte abrupta paga o TTL."""
    # TTL longo de propósito: prova que o desligamento ordenado NÃO espera o
    # TTL. Se esperasse, este teste levaria 60s em vez de segundos.
    a = fabrica_eleicao("c1", "10.0.0.1:50051", ttl="30s", lock_delay="0s")
    b = fabrica_eleicao("c2", "10.0.0.2:50051", ttl="30s", lock_delay="0s")
    a.iniciar()
    b.iniciar()
    assert esperar_ate(lambda: a.sou_lider() or b.sou_lider(), limite_s=15)

    lider, standby = (a, b) if a.sou_lider() else (b, a)
    lider.parar()
    # Muito menos que o TTL de 30s: a liberação é explícita.
    assert esperar_ate(standby.sou_lider, limite_s=20)
