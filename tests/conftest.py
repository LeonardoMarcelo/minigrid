"""Fixtures compartilhadas pelos testes do MiniGrid.

Boa parte dos testes deste projeto é de integração contra a infraestrutura
real do `docker-compose.yml`, não contra simulações. Isso é deliberado: o que
está sendo construído é um middleware, e as propriedades que interessam
— fila durável, lock de sessão, reentrega após falha — não existem em um
dublê. Um teste com RabbitMQ simulado provaria que o nosso código chama
`basic_nack`, não que a tarefa volta para a fila.

Quando a infraestrutura não está de pé, os testes PULAM com a instrução de
como subi-la, em vez de falharem com erro de conexão.
"""

import os
import time

import pytest


def esperar_ate(condicao, limite_s: float = 5.0, passo_s: float = 0.05) -> bool:
    """Espera `condicao()` virar verdadeira. Devolve se conseguiu.

    Existe porque as entregas AMQP chegam por callback na thread do IOLoop do
    pika: o teste não "processa eventos", ele observa o efeito aparecer. Uma
    asserção logo depois de publicar seria uma corrida — e passaria ou falharia
    conforme a carga da máquina, que é o pior tipo de teste.
    """
    prazo = time.monotonic() + limite_s
    while time.monotonic() < prazo:
        if condicao():
            return True
        time.sleep(passo_s)
    return condicao()


URL_RABBITMQ = os.environ.get("RABBITMQ_TESTE") or os.environ.get(
    "RABBITMQ", "amqp://minigrid:minigrid@localhost:5672/"
)
ENDERECO_CONSUL = os.environ.get("CONSUL_TESTE") or "localhost:8500"
ENDPOINT_S3 = os.environ.get("S3_ENDPOINT_TESTE") or "http://localhost:9000"
CHAVE_S3 = os.environ.get("S3_ACCESS_KEY", "minigrid")
SEGREDO_S3 = os.environ.get("S3_SECRET_KEY", "1f0c7a94e3b58d26c4a9f7e03b1d68ab")
BALDE_S3 = os.environ.get("S3_BALDE", "minigrid")


@pytest.fixture
def canal():
    """Canal AMQP com a topologia declarada e as filas de tarefa vazias.

    O purge é o que torna as contagens de mensagem determinísticas: sem ele,
    um teste que deixa mensagem na fila quebra o seguinte.
    """
    from minigrid.middleware import mensageria, transporte

    try:
        conexao = transporte.conexao_amqp(URL_RABBITMQ)
    except Exception as erro:
        pytest.skip(
            f"RabbitMQ indisponível em {URL_RABBITMQ} ({erro}). Suba com: docker compose up -d"
        )

    ch = conexao.channel()
    mensageria.declarar_topologia(ch)
    for fila in mensageria.FILAS_DE_TAREFA:
        ch.queue_purge(fila)
    yield ch
    try:
        conexao.close()
    except Exception:
        pass


@pytest.fixture
def armazem():
    """Armazém de blobs apontado para o serviço do compose, com prefixo isolado.

    Cada teste grava sob um prefixo próprio para não enxergar o lixo do
    anterior — mais barato e mais confiável que apagar o balde entre testes.
    """
    from minigrid.middleware.blobs import ArmazemBlobs

    armazem = ArmazemBlobs(ENDPOINT_S3, CHAVE_S3, SEGREDO_S3, balde=BALDE_S3)
    try:
        armazem.garantir_balde()
    except Exception as erro:
        pytest.skip(
            f"Armazém indisponível em {ENDPOINT_S3} ({erro}). Suba com: docker compose up -d"
        )
    return armazem


@pytest.fixture
def consul():
    """Cliente do Consul apontado para o serviço do compose.

    Limpa o prefixo `minigrid/` antes de entregar, para teste de eleição e de
    checkpoint não herdarem estado de execução anterior.
    """
    from minigrid.middleware.consul import ClienteConsul

    cliente = ClienteConsul(ENDERECO_CONSUL)
    try:
        cliente.kv_remover("minigrid", recursivo=True)
    except Exception as erro:
        pytest.skip(
            f"Consul indisponível em {ENDERECO_CONSUL} ({erro}). Suba com: docker compose up -d"
        )
    return cliente


@pytest.fixture
def repo(consul):
    from minigrid.middleware.checkpoints import RepositorioCheckpoints

    return RepositorioCheckpoints(consul)


def descritor_qualquer(**sobrescritas):
    """Um `DescritorTarefa` válido e sem afinidade, para testes de mensageria."""
    from minigrid.tipos import Afinidade, DescritorTarefa, Runtime

    campos = {
        "id_tarefa": "t1",
        "runtime": Runtime.PYTHON,
        "afinidade": Afinidade.QUALQUER,
        "codigo": "def executar(entrada, estado, salvar):\n    return {'ok': True}",
        "ponto_de_entrada": "executar",
        "entrada": {},
    }
    campos.update(sobrescritas)
    return DescritorTarefa(**campos)
