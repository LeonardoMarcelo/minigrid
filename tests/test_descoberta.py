"""Nomeação e descoberta no serviço de nomes (requisito F).

O enunciado é explícito: "os trabalhadores não devem ter endereços fixos: ao
iniciar, cada um se registra em um serviço de nomes". Neste sistema a coisa vai
além — o trabalhador não tem endereço NENHUM. Ele não escuta porta, é um
consumidor de fila. O registro existe para visibilidade e escalonamento, não
para que alguém o chame.

O que estes testes verificam, em ordem de importância:

- um trabalhador registrado aparece entre os saudáveis;
- um trabalhador que PARA DE BATER no check desaparece sozinho, sem ninguém
  removê-lo. É o que faz o sistema perceber uma morte abrupta;
- o cliente acha o coordenador líder por TAG, nunca por endereço configurado;
- o lock de sessão é exclusivo — a base da eleição da Tarefa 8.
"""

import platform
import time

import pytest

from conftest import esperar_ate
from minigrid.middleware.descoberta import (
    RegistroTrabalhador,
    identidade_local,
    resolver_lider,
)
from minigrid.tipos import ResolucaoFalhou

pytestmark = pytest.mark.integracao


def _ids_saudaveis(consul, nome="trabalhador"):
    return [s["Service"]["ID"] for s in consul.servicos_saudaveis(nome)]


def test_trabalhador_registrado_aparece_entre_os_saudaveis(consul):
    registro = RegistroTrabalhador(consul, "trab-teste", {"arquitetura": "x86_64"})
    registro.entrar()
    try:
        assert esperar_ate(lambda: "trab-teste" in _ids_saudaveis(consul))
    finally:
        registro.sair()


def test_identidade_local_reporta_a_arquitetura_da_maquina(consul):
    identidade = identidade_local()
    assert identidade["arquitetura"] == platform.machine()
    assert identidade["ambiente"] == "conteiner"
    assert int(identidade["cpus"]) >= 1


def test_metadados_do_registro_viajam_como_string(consul):
    """`Meta` do Consul só aceita string — a conversão é da fronteira, não do autor."""
    registro = RegistroTrabalhador(
        consul, "trab-meta", {"arquitetura": "aarch64", "runtimes": ["python", "legado"]}
    )
    registro.entrar()
    try:
        assert esperar_ate(lambda: "trab-meta" in _ids_saudaveis(consul))
        meta = next(
            s["Service"]["Meta"]
            for s in consul.servicos_saudaveis("trabalhador")
            if s["Service"]["ID"] == "trab-meta"
        )
        assert meta["runtimes"] == "python,legado"
        assert meta["arquitetura"] == "aarch64"
    finally:
        registro.sair()


def test_trabalhador_que_para_de_bater_fica_critico(consul):
    """Morte abrupta: ninguém remove o nó, ele expira sozinho pelo TTL."""
    registro = RegistroTrabalhador(consul, "trab-morto", {}, ttl="2s")
    registro.entrar()
    assert esperar_ate(lambda: "trab-morto" in _ids_saudaveis(consul))

    registro.parar_batidas()  # simula o processo morto, SEM desregistrar
    assert esperar_ate(lambda: "trab-morto" not in _ids_saudaveis(consul), limite_s=15)


def test_trabalhador_que_sai_some_na_hora(consul):
    """Desligamento ordenado não espera TTL: o nó se despede."""
    registro = RegistroTrabalhador(consul, "trab-educado", {})
    registro.entrar()
    assert esperar_ate(lambda: "trab-educado" in _ids_saudaveis(consul))
    registro.sair()
    assert esperar_ate(lambda: "trab-educado" not in _ids_saudaveis(consul))


def test_resolver_lider_devolve_o_endereco_do_registro_com_a_tag(consul):
    consul.registrar_servico(
        "coordenador", "c1", {}, "15s", endereco="10.0.0.9", porta=50051, tags=["lider"]
    )
    consul.passar_check("ttl-c1")
    try:
        assert esperar_ate(lambda: _tenta_resolver(consul) == "10.0.0.9:50051")
    finally:
        consul.desregistrar_servico("c1")


def _tenta_resolver(consul):
    try:
        return resolver_lider(consul)
    except ResolucaoFalhou:
        return None


def test_coordenador_sem_a_tag_lider_nao_e_resolvido(consul):
    """Os dois coordenadores se registram; só o líder carrega a tag."""
    consul.registrar_servico(
        "coordenador", "c-standby", {}, "15s", endereco="10.0.0.8", porta=50051
    )
    consul.passar_check("ttl-c-standby")
    try:
        assert esperar_ate(lambda: len(consul.servicos_saudaveis("coordenador")) >= 1)
        with pytest.raises(ResolucaoFalhou):
            resolver_lider(consul)
    finally:
        consul.desregistrar_servico("c-standby")


def test_coordenador_que_nao_bate_no_check_e_invisivel_ao_cliente(consul):
    """Uma verificação TTL nasce CRÍTICA. Registrar não basta: tem de afirmar vida.

    Este teste existe porque a armadilha é silenciosa e caríssima: um
    coordenador que toma o lock, ganha a tag `lider` e esquece de bater no
    check fica invisível a `?passing=true`. O sistema teria um líder eleito e
    nenhum cliente capaz de encontrá-lo. É por isso que a eleição da Tarefa 8
    bate no check, e não só manipula a tag.
    """
    consul.registrar_servico(
        "coordenador", "c-mudo", {}, "15s", endereco="10.0.0.7", porta=50051, tags=["lider"]
    )
    try:
        # Sem passar_check: permanece crítico, logo filtrado.
        with pytest.raises(ResolucaoFalhou):
            resolver_lider(consul)
    finally:
        consul.desregistrar_servico("c-mudo")


def test_resolver_lider_sem_ninguem_eleito_levanta(consul):
    with pytest.raises(ResolucaoFalhou):
        resolver_lider(consul)


def test_lock_so_e_adquirido_por_uma_sessao(consul):
    s1 = consul.criar_sessao("15s", "5s")
    s2 = consul.criar_sessao("15s", "5s")
    assert consul.adquirir("minigrid/teste-lock", s1, {"quem": "um"}) is True
    assert consul.adquirir("minigrid/teste-lock", s2, {"quem": "dois"}) is False


def test_lock_liberado_pode_ser_tomado_pelo_outro(consul):
    s1 = consul.criar_sessao("15s", "0s")
    s2 = consul.criar_sessao("15s", "0s")
    assert consul.adquirir("minigrid/teste-lock2", s1, {"quem": "um"}) is True
    consul.liberar("minigrid/teste-lock2", s1)
    assert esperar_ate(lambda: consul.adquirir("minigrid/teste-lock2", s2, {"quem": "dois"}))


def test_sessao_expirada_libera_o_lock_sozinha(consul):
    """É este mecanismo, e só ele, que faz a eleição automática funcionar.

    O líder não precisa liberar nada ao morrer — e um líder que morre
    abruptamente não teria como. A sessão expira pelo TTL e o Consul libera.
    """
    curta = consul.criar_sessao("10s", "0s")
    outra = consul.criar_sessao("15s", "0s")
    assert consul.adquirir("minigrid/teste-lock3", curta, {"quem": "morre"}) is True
    # Não renovar: a sessão expira sozinha.
    assert esperar_ate(
        lambda: consul.adquirir("minigrid/teste-lock3", outra, {"quem": "assume"}),
        limite_s=35,
    )


def test_esperar_mudanca_devolve_quando_a_chave_muda(consul):
    import threading

    consul.kv_escrever("minigrid/vigiada", {"v": 1})
    indice, _ = consul.esperar_mudanca("minigrid/vigiada", 0, espera="1s")

    def escrever_depois():
        time.sleep(0.5)
        consul.kv_escrever("minigrid/vigiada", {"v": 2})

    threading.Thread(target=escrever_depois, daemon=True).start()
    novo_indice, valor = consul.esperar_mudanca("minigrid/vigiada", indice, espera="10s")
    assert novo_indice > indice
    assert valor == {"v": 2}
