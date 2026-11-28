"""Comunicação orientada a mensagens (requisito C).

Dois mecanismos distintos, de propósito, e os testes mantêm a distinção:

- FILAS DE TRABALHO, duráveis, uma mensagem para um consumidor. É o que dá
  desacoplamento no tempo: tarefa submetida sem nenhum trabalhador vivo espera
  na fila em vez de ser recusada.
- EXCHANGE DE EVENTOS, publicação/assinatura, uma mensagem para N assinantes.
  É o que permite o painel e vários clientes acompanharem a mesma tarefa.
"""

import pytest

from conftest import descritor_qualquer, esperar_ate
from minigrid.middleware.mensageria import (
    EXCHANGE_EVENTOS,
    EXCHANGE_TAREFAS,
    assinar_eventos,
    chave_roteamento,
    declarar_topologia,
    nome_fila,
    publicar_evento,
    publicar_tarefa,
)
from minigrid.tipos import Afinidade, Estado, FalhaDePublicacao, Runtime

pytestmark = pytest.mark.integracao


def test_nome_de_fila_e_chave_seguem_runtime_ponto_afinidade():
    assert nome_fila(Runtime.PYTHON, Afinidade.ARM64) == "minigrid.tarefas.python.arm64"
    assert chave_roteamento(Runtime.JVM, Afinidade.QUALQUER) == "jvm.qualquer"


def test_tarefa_publicada_sem_nenhum_consumidor_espera_na_fila(canal):
    """Foco de revisão 1: ninguém vivo para executar, e a tarefa não se perde."""
    publicar_tarefa(canal, descritor_qualquer(id_tarefa="espera"))
    fila = canal.queue_declare(
        nome_fila(Runtime.PYTHON, Afinidade.QUALQUER), durable=True, passive=True
    )
    assert fila.method.message_count == 1


def test_fila_e_duravel_e_mensagem_persistente(canal):
    publicar_tarefa(canal, descritor_qualquer(id_tarefa="duravel"))
    recebido = canal.basic_get(nome_fila(Runtime.PYTHON, Afinidade.QUALQUER), auto_ack=False)
    assert recebido[1].delivery_mode == 2


def test_tarefa_devolvida_para_a_fila_pode_ser_reentregue(canal):
    publicar_tarefa(canal, descritor_qualquer(id_tarefa="volta"))
    fila = nome_fila(Runtime.PYTHON, Afinidade.QUALQUER)
    metodo, _, _ = canal.basic_get(fila)
    canal.basic_nack(metodo.delivery_tag, requeue=True)
    assert canal.basic_get(fila)[0] is not None


def test_descritor_atravessa_a_fila_sem_perder_nada(canal):
    original = descritor_qualquer(id_tarefa="ida-e-volta", entrada={"amostras": 1000})
    publicar_tarefa(canal, original)
    import json

    from minigrid.tipos import DescritorTarefa

    _, _, corpo = canal.basic_get(nome_fila(Runtime.PYTHON, Afinidade.QUALQUER))
    assert DescritorTarefa.de_json(json.loads(corpo)) == original


def test_tarefa_com_afinidade_vai_para_a_fila_daquela_arquitetura(canal):
    publicar_tarefa(canal, descritor_qualquer(id_tarefa="so-arm", afinidade=Afinidade.ARM64))
    so_arm = canal.queue_declare(
        nome_fila(Runtime.PYTHON, Afinidade.ARM64), durable=True, passive=True
    )
    qualquer = canal.queue_declare(
        nome_fila(Runtime.PYTHON, Afinidade.QUALQUER), durable=True, passive=True
    )
    assert (so_arm.method.message_count, qualquer.method.message_count) == (1, 0)


def test_publicacao_sem_fila_de_destino_falha_em_vez_de_sumir(canal):
    """Uma tarefa aceita e silenciosamente descartada é o pior caso possível.

    O cliente receberia um id e a tarefa nunca rodaria. Publicação é
    `mandatory`, então chave sem fila vira erro na cara de quem publicou.
    """
    canal.exchange_declare(EXCHANGE_TAREFAS, exchange_type="direct", durable=True)
    with pytest.raises(FalhaDePublicacao):
        publicar_tarefa(canal, descritor_qualquer(id_tarefa="orfa"), chave="runtime.inexistente")


def test_evento_chega_a_todos_os_assinantes_do_padrao(canal):
    recebidos_a, recebidos_b = [], []
    assinar_eventos(canal, "tarefa.#", recebidos_a.append)
    assinar_eventos(canal, "tarefa.t9.#", recebidos_b.append)
    publicar_evento(canal, "t9", Estado.EM_EXECUCAO, {"progresso": "0.5"})
    assert esperar_ate(lambda: len(recebidos_a) == 1 and len(recebidos_b) == 1)


def test_assinante_de_outra_tarefa_nao_recebe(canal):
    recebidos = []
    assinar_eventos(canal, "tarefa.outra.#", recebidos.append)
    publicar_evento(canal, "t9", Estado.CONCLUIDA, {})
    # Espera-se que nada chegue; só um evento de outra tarefa confirma que o
    # caminho de entrega está vivo e que o silêncio é filtragem, não atraso.
    testemunha = []
    assinar_eventos(canal, "tarefa.t9.#", testemunha.append)
    publicar_evento(canal, "t9", Estado.CONCLUIDA, {})
    assert esperar_ate(lambda: len(testemunha) >= 1)
    assert recebidos == []


def test_evento_entregue_chega_como_objeto_de_dominio(canal):
    recebidos = []
    assinar_eventos(canal, "tarefa.#", recebidos.append)
    publicar_evento(
        canal,
        "t10",
        Estado.EM_EXECUCAO,
        {"progresso": "0.42", "trabalhador": "trab-arm", "arquitetura": "aarch64"},
    )
    assert esperar_ate(lambda: len(recebidos) >= 1)
    evento = recebidos[0]
    assert evento.id_tarefa == "t10"
    assert evento.estado is Estado.EM_EXECUCAO
    assert evento.progresso == 0.42  # string no checkpoint, float para exibição
    assert evento.arquitetura == "aarch64"


def test_evento_sem_assinante_nenhum_nao_e_erro(canal):
    """Estado divulgado quando ninguém está ouvindo é normal, não falha.

    Ao contrário da fila de tarefas: perder um evento de progresso é
    irrelevante, perder uma tarefa não é. É por isso que só a publicação de
    tarefa é `mandatory`.
    """
    canal.exchange_declare(EXCHANGE_EVENTOS, exchange_type="topic", durable=True)
    publicar_evento(canal, "ninguem-ouve", Estado.CONCLUIDA, {})


def test_declarar_topologia_pode_rodar_duas_vezes(canal):
    """Todo componente declara a topologia ao subir; não pode haver conflito."""
    declarar_topologia(canal)
    declarar_topologia(canal)
