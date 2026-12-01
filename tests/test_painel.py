"""Painel de monitoramento (requisito C).

O enunciado pede que as mudanças de estado sejam divulgadas "de modo que
vários clientes e um painel de monitoramento possam acompanhá-las". O painel é
a prova disso: ele assina a exchange DIRETAMENTE, não consulta o coordenador.
Se passasse pelo coordenador, não provaria nada sobre publicação e assinatura —
seria apenas um segundo cliente de RPC.

O teste do fluxo SSE é o que fecha o requisito: um evento publicado no broker
aparece no navegador sem ninguém pedir.
"""

import json

import pytest
from fastapi.testclient import TestClient

from conftest import ENDERECO_CONSUL, URL_RABBITMQ, esperar_ate
from minigrid.middleware import mensageria
from minigrid.middleware.descoberta import RegistroTrabalhador
from minigrid.tipos import Estado, Evento

pytestmark = pytest.mark.integracao


@pytest.fixture
def cliente_web(monkeypatch, consul, canal):
    """Painel apontado para a infraestrutura do compose."""
    monkeypatch.setenv("CONSUL", ENDERECO_CONSUL)
    monkeypatch.setenv("RABBITMQ", URL_RABBITMQ)

    from minigrid.painel import app as modulo

    with TestClient(modulo.app) as cliente:
        yield cliente


def test_saude_responde(cliente_web):
    assert cliente_web.get("/saude").status_code == 200


def test_a_pagina_e_servida(cliente_web):
    resposta = cliente_web.get("/")
    assert resposta.status_code == 200
    assert "MiniGrid" in resposta.text


def test_tarefas_listam_estado_e_arquitetura(cliente_web, consul):
    consul.kv_escrever(
        "minigrid/tarefas/t1/estado",
        {"estado": "concluida", "arquitetura": "aarch64", "progresso": 1.0},
    )
    tarefas = cliente_web.get("/api/tarefas").json()
    alvo = next(t for t in tarefas if t["id_tarefa"] == "t1")
    assert alvo["estado"] == "concluida" and alvo["arquitetura"] == "aarch64"


def test_tarefas_vem_do_kv_e_nao_do_que_o_painel_presenciou(cliente_web, consul):
    """O painel pode ser aberto no meio da execução e tem de mostrar a verdade.

    Se ele só soubesse dos eventos que presenciou, abrir o navegador depois do
    começo mostraria uma grade vazia com o sistema cheio de trabalho — e no
    vídeo isso pareceria defeito.
    """
    consul.kv_escrever(
        "minigrid/tarefas/anterior/estado",
        {"estado": "concluida", "arquitetura": "x86_64", "progresso": 1.0},
    )
    ids = [t["id_tarefa"] for t in cliente_web.get("/api/tarefas").json()]
    assert "anterior" in ids


def test_trabalhadores_vem_do_servico_de_nomes(cliente_web, consul):
    registro = RegistroTrabalhador(
        consul,
        "trab-painel",
        {"arquitetura": "x86_64", "ambiente": "conteiner", "runtimes": ["python", "legado"]},
    )
    registro.entrar()
    try:
        assert esperar_ate(
            lambda: any(
                t["id"] == "trab-painel" for t in cliente_web.get("/api/trabalhadores").json()
            )
        )
        alvo = next(
            t for t in cliente_web.get("/api/trabalhadores").json() if t["id"] == "trab-painel"
        )
        assert alvo["arquitetura"] == "x86_64"
        # `Meta` do Consul é string; o painel desfaz a vírgula.
        assert alvo["runtimes"] == ["python", "legado"]
    finally:
        registro.sair()


def test_coordenadores_mostram_qual_e_o_lider(cliente_web, consul):
    """Requisito F na tela: duas réplicas, uma marcada líder."""
    consul.registrar_servico(
        "coordenador", "c-um", {}, "15s", endereco="10.0.0.1", porta=50051, tags=["lider"]
    )
    consul.passar_check("ttl-c-um")
    consul.registrar_servico("coordenador", "c-dois", {}, "15s", endereco="10.0.0.2", porta=50051)
    consul.passar_check("ttl-c-dois")
    try:
        assert esperar_ate(lambda: len(cliente_web.get("/api/coordenadores").json()) == 2)
        replicas = cliente_web.get("/api/coordenadores").json()
        lideres = [r for r in replicas if r["lider"]]
        assert len(lideres) == 1 and lideres[0]["id"] == "c-um"
    finally:
        consul.desregistrar_servico("c-um")
        consul.desregistrar_servico("c-dois")


def test_catalogo_mostra_nativos_e_legado(cliente_web, consul):
    consul.kv_escrever(
        "minigrid/catalogo/monte_carlo_pi",
        {"nome": "monte_carlo_pi", "tipo": "nativo", "interface": "função Python"},
    )
    consul.kv_escrever(
        "minigrid/catalogo/imagem-convert",
        {"nome": "imagem-convert", "tipo": "legado", "interface": "linha de comando"},
    )
    tipos = {s["nome"]: s["tipo"] for s in cliente_web.get("/api/catalogo").json()}
    assert tipos["monte_carlo_pi"] == "nativo"
    assert tipos["imagem-convert"] == "legado"


def test_chamadas_interceptadas_aparecem_com_tempo(cliente_web):
    from minigrid.middleware.interceptadores import RegistroChamada
    from minigrid.painel import app as modulo

    modulo._estado["chamadas"].adicionar(
        RegistroChamada(
            metodo="/minigrid.MiniGrid/Submeter",
            origem="ipv4:127.0.0.1:5555",
            instante="2026-11-28T00:00:00Z",
            duracao_ms=12.5,
            codigo="OK",
            id_tarefa=None,
        )
    )
    chamadas = cliente_web.get("/api/chamadas").json()
    assert chamadas[0]["duracao_ms"] == 12.5
    assert chamadas[0]["codigo"] == "OK"


def test_fluxo_sse_emite_o_evento_publicado(cliente_web, canal):
    """O requisito C fechado: evento no broker chega ao navegador sem pedir."""
    with cliente_web.stream("GET", "/eventos") as fluxo:
        linhas = fluxo.iter_lines()
        mensageria.publicar_evento(
            canal,
            "t-sse",
            Estado.EM_EXECUCAO,
            {"progresso": "0.50", "arquitetura": "aarch64"},
        )
        carga = None
        for linha in linhas:
            if linha.startswith("data:"):
                carga = json.loads(linha[len("data:") :])
                break
        assert carga is not None, "o fluxo SSE não entregou nada"
        assert carga["id_tarefa"] == "t-sse"
        assert carga["estado"] == "em_execucao"
        assert carga["arquitetura"] == "aarch64"


def test_a_pagina_nao_monta_tabela_por_concatenacao_de_html():
    """O campo `detalhe` carrega exceção de código enviado pelo usuário.

    Interpolar isso em HTML transformaria o mecanismo de mobilidade de código
    do requisito E em um vetor de script no painel de quem está observando a
    demonstração. A montagem é por DOM, e este teste impede a regressão.
    """
    import pathlib

    pagina = pathlib.Path("minigrid/painel/estatico/index.html").read_text(encoding="utf-8")
    assert "innerHTML" not in pagina
    assert "textContent" in pagina


def test_as_chamadas_do_coordenador_chegam_ao_painel(cliente_web, canal):
    """O painel é OUTRO processo: sem publicação, a aba ficaria sempre vazia.

    Este teste existe porque a lacuna era silenciosa — o endpoint respondia
    200 com lista vazia, e nada no sistema indicava que o requisito A tinha
    perdido a sua demonstração visual.
    """
    from conftest import esperar_ate
    from minigrid.middleware import mensageria
    from minigrid.middleware.interceptadores import RegistroChamada

    mensageria.publicar_chamada(
        canal,
        RegistroChamada(
            metodo="/minigrid.MiniGrid/Submeter",
            origem="ipv4:10.0.1.7:52314",
            instante="2026-11-28T20:00:00Z",
            duracao_ms=7.25,
            codigo="OK",
            id_tarefa=None,
        ),
    )
    assert esperar_ate(
        lambda: any(
            c.get("origem") == "ipv4:10.0.1.7:52314"
            for c in cliente_web.get("/api/chamadas").json()
        ),
        limite_s=10,
    )


def test_o_gancho_de_publicacao_nao_derruba_a_chamada_que_mede():
    """Métrica que falha não pode quebrar o sistema que ela observa."""
    from minigrid.middleware.interceptadores import RegistroChamada, RegistroChamadas

    def explode(_registro):
        raise RuntimeError("broker fora do ar")

    registro = RegistroChamadas(ao_registrar=explode)
    registro.adicionar(
        RegistroChamada(
            metodo="/x/Y", origem="o", instante="i", duracao_ms=1.0, codigo="OK", id_tarefa=None
        )
    )
    assert len(registro.ultimas()) == 1


def test_cada_assinante_sse_recebe_TODOS_os_eventos():
    """Difusão, não balanceamento de carga.

    O painel tinha UMA `asyncio.Queue` compartilhada, e `Queue.get()` entrega
    cada item a um único consumidor. Com duas abas abertas — o caso da
    gravação, painel no navegador e no projetor — os eventos se dividiam: uma
    aba via `em_execucao` e `concluida`, a outra via `migrada`, e nenhuma via a
    sequência inteira. Fica especialmente ruim porque a tese declarada do
    módulo é ser a prova de que publicação/assinatura serve a mais de um
    assinante.
    """
    import asyncio

    from minigrid.painel import app as modulo

    async def exercitar():
        modulo._assinantes.clear()
        a = modulo._registrar_assinante()
        b = modulo._registrar_assinante()
        try:
            modulo._difundir(Evento(id_tarefa="t1", estado=Estado.EM_EXECUCAO, instante="agora"))
            modulo._difundir(Evento(id_tarefa="t1", estado=Estado.CONCLUIDA, instante="agora"))
            de_a = [(await asyncio.wait_for(a.get(), 1)).estado for _ in range(2)]
            de_b = [(await asyncio.wait_for(b.get(), 1)).estado for _ in range(2)]
            return de_a, de_b
        finally:
            modulo._remover_assinante(a)
            modulo._remover_assinante(b)

    de_a, de_b = asyncio.run(exercitar())
    assert de_a == [Estado.EM_EXECUCAO, Estado.CONCLUIDA]
    assert de_b == [Estado.EM_EXECUCAO, Estado.CONCLUIDA], (
        "o segundo assinante não recebeu os mesmos eventos: a fila está sendo "
        "balanceada entre as abas em vez de difundida"
    )


def test_assinante_que_desconecta_e_removido():
    """Senão cada recarga de página vaza uma fila que ninguém mais lê."""
    import asyncio

    from minigrid.painel import app as modulo

    async def exercitar():
        modulo._assinantes.clear()
        fila = modulo._registrar_assinante()
        assert len(modulo._assinantes) == 1
        modulo._remover_assinante(fila)
        return len(modulo._assinantes)

    assert asyncio.run(exercitar()) == 0
