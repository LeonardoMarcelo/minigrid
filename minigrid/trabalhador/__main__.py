"""Processo do trabalhador conteinerizado.

    python -m minigrid.trabalhador

Sobe nos dois hosts com a MESMA imagem e o MESMO comando. O que muda entre a
EC2 x86 e a EC2 Graviton não é configuração: é a arquitetura do processador, e
o próprio processo a descobre com `platform.machine()`. Isso é o requisito D
funcionando — um binário multi-arquitetura, dois nós heterogêneos, zero
condicional de plataforma no código.
"""

import logging
import os
import signal
import sys

from minigrid.middleware import transporte
from minigrid.middleware.blobs import ArmazemBlobs
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import RegistroTrabalhador, identidade_local
from minigrid.trabalhador.consumidor import Trabalhador
from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

registrador = logging.getLogger("minigrid.trabalhador")


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("NIVEL_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    identidade = identidade_local()
    registrador.info(
        "trabalhador %s em %s, runtimes %s",
        identidade["id"],
        identidade["arquitetura"],
        identidade["runtimes"],
    )

    consul = ClienteConsul(os.environ["CONSUL"])
    conexao = transporte.conexao_amqp(os.environ["RABBITMQ"])
    armazem = ArmazemBlobs(
        os.environ.get("S3_ENDPOINT"),
        os.environ["S3_ACCESS_KEY"],
        os.environ["S3_SECRET_KEY"],
        balde=os.environ.get("S3_BALDE", "minigrid"),
    )
    armazem.garantir_balde()

    trabalhador = Trabalhador(
        consul,
        conexao,
        armazem,
        identidade,
        limite_tarefa_s=int(os.environ.get("LIMITE_TAREFA_SEGUNDOS", "300")),
        detector=DetectorSobrecarga(
            float(os.environ.get("LIMIAR_SOBRECARGA", "2.0")),
            # Janela entre pedidos de migração por sobrecarga. Sem ela o
            # gatilho vira laço quando este é o único nó apto — ver o
            # docstring de `sobrecarga.py`, com o que foi medido.
            float(os.environ.get("ESPERA_SOBRECARGA", "60")),
        ),
    )
    trabalhador.anunciar_catalogo()

    registro = RegistroTrabalhador(consul, identidade["id"], identidade)
    registro.entrar()

    def _ao_sinal(_s, _q):
        # Primeiro gatilho de migração: devolve a tarefa em andamento à fila
        # COM o checkpoint, para outro nó retomá-la em segundos em vez de
        # esperar o TTL do broker.
        registrador.info("SIGTERM recebido: devolvendo trabalho e saindo")
        trabalhador.parar(devolver=True)
        registro.sair()

    signal.signal(signal.SIGTERM, _ao_sinal)
    signal.signal(signal.SIGINT, _ao_sinal)

    try:
        trabalhador.iniciar()  # bloqueia a thread principal, por causa do SIGALRM
    finally:
        registro.sair()
        try:
            conexao.close()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
