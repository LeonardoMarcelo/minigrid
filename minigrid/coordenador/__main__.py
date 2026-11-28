"""Processo do coordenador. Duas réplicas disso sobem no `docker-compose.yml`.

    python -m minigrid.coordenador

Lê tudo do ambiente, nada de argumento de linha de comando: é o que permite as
duas réplicas serem o MESMO serviço do compose com `IDENTIDADE` diferente.
"""

import logging
import os
import signal
import sys
import threading
from concurrent import futures

import grpc

from minigrid.api_gerada import minigrid_pb2_grpc
from minigrid.coordenador.eleicao import Eleicao
from minigrid.coordenador.materializador import Materializador
from minigrid.coordenador.servidor import ServicoMiniGrid
from minigrid.coordenador.vigia import VigiaDeTarefas
from minigrid.middleware import mensageria, transporte
from minigrid.middleware.blobs import ArmazemBlobs
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.interceptadores import InterceptadorServidor, RegistroChamadas

registrador = logging.getLogger("minigrid.coordenador")


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("NIVEL_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    identidade = os.environ.get("IDENTIDADE", "coordenador-1")
    porta = int(os.environ.get("PORTA_COORDENADOR", "50051"))
    # O endereço que o coordenador ANUNCIA é o nome dele na rede do compose,
    # não o IP que ele descobriria sozinho: é por esse nome que os outros
    # contêineres o alcançam, e é ele que o cliente recebe do serviço de nomes.
    endereco = f"{os.environ.get('ANUNCIAR_COMO', identidade)}:{porta}"

    consul = ClienteConsul(os.environ["CONSUL"])
    conexao = transporte.conexao_amqp(os.environ["RABBITMQ"])
    canal = conexao.channel()
    mensageria.declarar_topologia(canal)

    armazem = ArmazemBlobs(
        os.environ.get("S3_ENDPOINT"),
        os.environ["S3_ACCESS_KEY"],
        os.environ["S3_SECRET_KEY"],
        balde=os.environ.get("S3_BALDE", "minigrid"),
    )
    armazem.garantir_balde()

    # O gancho publica cada chamada interceptada na exchange de eventos, para
    # o painel — que é outro processo — poder mostrá-las. Sem isto o requisito
    # A ficaria sem demonstração visual.
    chamadas = RegistroChamadas(ao_registrar=lambda r: mensageria.publicar_chamada(canal, r))
    eleicao = Eleicao(ClienteConsul(os.environ["CONSUL"]), identidade, endereco)

    # O materializador roda nas DUAS réplicas, sempre. O vigia roda só quando
    # esta réplica é a líder — ele republica estado, e duas réplicas fazendo
    # isso duplicaria eventos de migração.
    materializador = Materializador(consul, conexao)
    materializador.iniciar()

    vigia = VigiaDeTarefas(consul, canal, eleicao)
    eleicao.ao_assumir = vigia.iniciar
    eleicao.ao_perder = vigia.parar

    servidor = grpc.server(
        futures.ThreadPoolExecutor(max_workers=8),
        interceptors=[InterceptadorServidor(chamadas)],
        options=[
            ("grpc.max_receive_message_length", 16 * 1024 * 1024),
            ("grpc.max_send_message_length", 16 * 1024 * 1024),
        ],
    )
    minigrid_pb2_grpc.add_MiniGridServicer_to_server(
        ServicoMiniGrid(consul, conexao, armazem, chamadas, eleicao), servidor
    )
    servidor.add_insecure_port(f"[::]:{porta}")
    servidor.start()
    registrador.info("coordenador %s escutando em %s", identidade, endereco)

    # A eleição só começa depois de o servidor estar escutando: assumir a
    # liderança antes de poder atender deixaria uma janela em que o cliente
    # resolve o líder e recebe conexão recusada.
    eleicao.iniciar()

    encerrar = threading.Event()

    def _ao_sinal(_s, _q):
        registrador.info("coordenador %s encerrando", identidade)
        encerrar.set()

    signal.signal(signal.SIGTERM, _ao_sinal)
    signal.signal(signal.SIGINT, _ao_sinal)
    encerrar.wait()

    # Ordem importa: largar a liderança ANTES de parar de atender, para o
    # standby já estar no comando quando este servidor fechar a porta.
    eleicao.parar()
    vigia.parar()
    materializador.parar()
    servidor.stop(5).wait()
    conexao.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
