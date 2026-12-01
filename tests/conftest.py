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
SEGREDO_S3 = os.environ.get("S3_SECRET_KEY", "chave-de-teste-isto-nao-e-segredo")
BALDE_S3 = os.environ.get("S3_BALDE", "minigrid")


@pytest.fixture
def conexao():
    """Conexão AMQP. Componentes que abrem canal por assinatura precisam dela.

    O `Channel` da API thread-safe do pika não expõe a conexão de volta, então
    quem precisa criar canais — o `Acompanhar` do coordenador, o
    materializador — recebe a conexão, não um canal pronto.
    """
    from minigrid.middleware import transporte

    try:
        conexao = transporte.conexao_amqp(URL_RABBITMQ)
    except Exception as erro:
        pytest.skip(
            f"RabbitMQ indisponível em {URL_RABBITMQ} ({erro}). Suba com: docker compose up -d"
        )
    yield conexao
    try:
        conexao.close()
    except Exception:
        pass


@pytest.fixture
def canal(conexao):
    """Canal AMQP com a topologia declarada e as filas de tarefa vazias.

    O purge é o que torna as contagens de mensagem determinísticas: sem ele,
    um teste que deixa mensagem na fila quebra o seguinte.
    """
    from minigrid.middleware import mensageria

    ch = conexao.channel()
    mensageria.declarar_topologia(ch)
    for fila in mensageria.FILAS_DE_TAREFA:
        ch.queue_purge(fila)
    return ch


def mensagens_da_fila(nome_fila: str) -> dict:
    """Pergunta ao RabbitMQ quantas mensagens a fila tem, e em que condição.

    Distingue `ready` (esperando na fila) de `unacknowledged` (entregue a um
    consumidor que ainda não confirmou). A distinção importa: uma mensagem
    devolvida com `nack` é REENTREGUE na hora se o consumidor ainda está
    ativo, então ela não aparece em `ready` — e um teste que olhasse só ali
    concluiria que a tarefa se perdeu, quando ela está em voo.
    """
    import requests

    usuario = os.environ.get("RABBITMQ_DEFAULT_USER", "minigrid")
    senha = os.environ.get("RABBITMQ_DEFAULT_PASS", "minigrid")
    base = os.environ.get("RABBITMQ_GESTAO", "http://localhost:15672")
    resposta = requests.get(f"{base}/api/queues/%2F/{nome_fila}", auth=(usuario, senha), timeout=5)
    if not resposta.ok:
        return {"prontas": 0, "nao_confirmadas": 0, "total": 0}
    dados = resposta.json()
    prontas = dados.get("messages_ready", 0)
    nao_confirmadas = dados.get("messages_unacknowledged", 0)
    return {
        "prontas": prontas,
        "nao_confirmadas": nao_confirmadas,
        "total": prontas + nao_confirmadas,
    }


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
        # Destruir as sessões vivas antes de limpar as chaves, nesta ordem.
        # Uma sessão de teste anterior que ainda detenha `minigrid/lider` faz o
        # Consul aplicar LockDelay sobre a chave, e o teste seguinte não
        # consegue eleger ninguém — foi exatamente o que derrubou dois testes
        # de eleição que passavam isolados. Teste que só passa sozinho é pior
        # que teste que falha.
        for sessao in cliente.sessoes():
            cliente.destruir_sessao(sessao["ID"])
        # Registros de AGENTE também vazam entre testes, e por um caminho
        # menos óbvio: a thread de eleição pode re-registrar o serviço depois
        # de `parar()` já ter desregistrado, porque ela estava no meio de uma
        # consulta bloqueante. O resíduo faz `resolver_lider` encontrar um
        # líder que não existe mais, e o teste de "sem coordenador nenhum"
        # passa a falhar — não por defeito, por sujeira.
        for nome_servico in list(cliente.servicos_do_agente()):
            cliente.desregistrar_servico(nome_servico)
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


def criar_png(diretorio, largura: int, altura: int, nome: str = "entrada.png"):
    """Escreve um PNG válido de cor única. Devolve o caminho.

    Escrito à mão com `zlib` e `struct` em vez de gerado pelo ImageMagick: o
    teste do wrapper precisa provar que o ImageMagick CONVERTEU, e usar o
    próprio ImageMagick para produzir a entrada confundiria as duas coisas.
    """
    import struct
    import zlib

    def pedaco(tipo: bytes, dados: bytes) -> bytes:
        return (
            struct.pack(">I", len(dados))
            + tipo
            + dados
            + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)  # 8 bits, RGB
    linhas = b"".join(b"\x00" + b"\xff\x00\x00" * largura for _ in range(altura))
    conteudo = (
        b"\x89PNG\r\n\x1a\n"
        + pedaco(b"IHDR", ihdr)
        + pedaco(b"IDAT", zlib.compress(linhas))
        + pedaco(b"IEND", b"")
    )
    caminho = diretorio / nome if hasattr(diretorio, "__truediv__") else None
    caminho.write_bytes(conteudo)
    return caminho


def dimensoes(caminho) -> tuple[int, int]:
    """Lê largura e altura do IHDR de um PNG, sem depender de biblioteca externa."""
    import struct

    dados = open(caminho, "rb").read(24)
    assert dados[:8] == b"\x89PNG\r\n\x1a\n", f"{caminho} não é PNG"
    return struct.unpack(">II", dados[16:24])


class _Interrompe(Exception):
    """Sinal interno: simula o trabalhador morrendo no meio de um bloco."""


def rodar_completo(tarefa, entrada: dict):
    """Roda a tarefa do começo ao fim, sem interrupção. O caso de referência."""
    return tarefa.executar(entrada, None, lambda *_: None)


def rodar_um_bloco(tarefa, entrada: dict, estado: dict | None = None):
    """Roda até o primeiro checkpoint e para. Devolve `(resultado, estado_salvo)`.

    `resultado` é `None` quando a tarefa não chegou ao fim, que é o caso
    normal aqui — o que interessa é o estado que ela salvou.
    """
    capturado: dict = {}

    def salvar(estado_novo, _progresso):
        capturado["estado"] = estado_novo
        raise _Interrompe

    try:
        resultado = tarefa.executar(entrada, estado, salvar)
    except _Interrompe:
        resultado = None
    return resultado, capturado.get("estado")


def rodar_com_interrupcao(tarefa, entrada: dict, interromper_no_bloco: int = 2):
    """Roda, interrompe no bloco N, e RETOMA do checkpoint em uma chamada nova.

    Chamada nova e não continuação: é assim que a migração acontece de verdade.
    O trabalhador de destino não herda nada do anterior além do checkpoint, e
    este ajudante reproduz exatamente essa condição.
    """
    capturado: dict = {}
    salvos = {"n": 0}

    def salvar(estado_novo, _progresso):
        capturado["estado"] = estado_novo
        salvos["n"] += 1
        if salvos["n"] >= interromper_no_bloco:
            raise _Interrompe

    try:
        return tarefa.executar(entrada, None, salvar)
    except _Interrompe:
        pass

    assert capturado.get("estado") is not None, "a tarefa não salvou checkpoint nenhum"
    return tarefa.executar(entrada, capturado["estado"], lambda *_: None)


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
