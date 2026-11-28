"""Camada de transporte.

Este módulo existe para que a camada de transporte do sistema seja uma coisa
que se pode apontar no código, e não um detalhe espalhado por dez arquivos.
Ele não tem lógica de domínio: só sabe abrir conexão.

São três protocolos, e cada um serve a um propósito diferente:

- AMQP sobre TCP para a distribuição de tarefas e a divulgação de estados
- HTTP/2 sobre TCP (gRPC) para as chamadas do cliente ao coordenador
- HTTP para o serviço de nomes e o armazém de blobos

A tabela de classificação dos fluxos no relatório é montada a partir desta
divisão.
"""

import grpc
import pika
import requests


def conexao_amqp(url: str) -> pika.Connection:
    """Abre conexão AMQP com IOLoop em thread própria.

    `pika.Connection` e não `BlockingConnection`, e o motivo é específico deste
    sistema: o trabalhador computa tarefas de milhões de iterações na mesma
    thread em que recebeu a mensagem. Com a conexão bloqueante, os heartbeats
    param durante a computação, o broker considera a conexão morta e
    reenfileira a tarefa — e a demonstração mostraria uma "migração" que era,
    na verdade, um defeito nosso. Aqui o IOLoop roda em segundo plano e os
    heartbeats seguem fluindo enquanto a tarefa calcula.

    `heartbeat` vem explícito porque é ele que faz o RabbitMQ perceber a morte
    ABRUPTA de um trabalhador e reenfileirar a mensagem não confirmada — o
    segundo gatilho de migração do requisito E depende desse prazo.
    """
    parametros = pika.URLParameters(url)
    parametros.heartbeat = 30
    parametros.blocked_connection_timeout = 60
    return pika.Connection(parametros)


def canal_grpc(endereco: str, interceptadores: tuple = ()) -> grpc.Channel:
    """Abre canal gRPC, opcionalmente com interceptadores do lado do cliente.

    Sem TLS de propósito: a rede é fechada por Security Group e o coordenador
    não é alcançável de fora da VPC. Está declarado assim nos não-objetivos do
    documento de design.
    """
    canal = grpc.insecure_channel(
        endereco,
        options=[
            # Resultado de tarefa pode ser uma imagem; 16 MB cobre com folga o
            # que este sistema transporta por RPC.
            ("grpc.max_receive_message_length", 16 * 1024 * 1024),
            ("grpc.max_send_message_length", 16 * 1024 * 1024),
        ],
    )
    if interceptadores:
        canal = grpc.intercept_channel(canal, *interceptadores)
    return canal


class _SessaoComTimeout(requests.Session):
    """Sessão HTTP que aplica um timeout padrão a toda requisição.

    `requests.Session` não tem timeout padrão, e requisição sem timeout pode
    pendurar para sempre. Aqui o padrão é aplicado e ainda pode ser
    sobrescrito por chamada — o que a consulta bloqueante do Consul precisa,
    porque ela espera de propósito.
    """

    def __init__(self, timeout_s: float):
        super().__init__()
        self._timeout = timeout_s

    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", self._timeout)
        return super().request(*args, **kwargs)


def sessao_http(timeout_s: float = 5.0) -> requests.Session:
    """Sessão HTTP com conexão reaproveitada e timeout padrão.

    Usada pelo cliente do Consul e pelo armazém de blobs. Reaproveitar a
    conexão importa aqui: o trabalhador bate no check TTL a cada 5 segundos
    durante toda a sua vida.
    """
    return _SessaoComTimeout(timeout_s)
