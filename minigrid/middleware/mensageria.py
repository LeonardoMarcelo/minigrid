"""Comunicação orientada a mensagens (requisito C do enunciado).

Dois mecanismos, com propriedades opostas de propósito:

FILAS DE TRABALHO — exchange `minigrid.tarefas`, tipo `direct`.
    Duráveis, mensagens persistentes, `prefetch=1`, confirmação manual. Uma
    tarefa vai para exatamente um trabalhador. Submeter sem nenhum trabalhador
    vivo deixa a mensagem esperando na fila, e é isso que o enunciado chama de
    desacoplamento no tempo. Publicação é `mandatory`: chave sem fila de
    destino vira erro, nunca uma tarefa aceita que desaparece em silêncio.

EXCHANGE DE EVENTOS — `minigrid.eventos`, tipo `topic`.
    Transiente, filas exclusivas e `auto_delete`, um evento para N assinantes.
    Perder um evento de progresso porque ninguém estava ouvindo é normal; é o
    oposto da fila de tarefas, e por isso aqui a publicação NÃO é `mandatory`.
"""

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime

import pika

from minigrid.tipos import (
    Afinidade,
    DescritorTarefa,
    Estado,
    Evento,
    FalhaDePublicacao,
    Runtime,
)

EXCHANGE_TAREFAS = "minigrid.tarefas"
EXCHANGE_EVENTOS = "minigrid.eventos"


def chave_roteamento(runtime: Runtime, afinidade: Afinidade) -> str:
    """`<runtime>.<afinidade>` — ex.: `python.arm64`."""
    return f"{runtime.value}.{afinidade.value}"


def nome_fila(runtime: Runtime, afinidade: Afinidade) -> str:
    """`minigrid.tarefas.<runtime>.<afinidade>`."""
    return f"minigrid.tarefas.{chave_roteamento(runtime, afinidade)}"


# Uma fila por combinação de runtime e afinidade.
#
# O documento de design listava quatro filas, só com `qualquer` e `arm64`. O
# produto completo é declarado aqui porque uma exchange `direct` DESCARTA em
# silêncio a mensagem cuja chave não tem fila: uma tarefa com afinidade
# `amd64` seria aceita, o cliente receberia um identificador, e ela nunca
# rodaria. Fila vazia não custa nada; tarefa perdida custa a confiança no
# sistema inteiro.
FILAS_DE_TAREFA: tuple[str, ...] = tuple(
    nome_fila(runtime, afinidade) for runtime in Runtime for afinidade in Afinidade
)


def declarar_topologia(canal) -> None:
    """Declara exchanges e filas. Idempotente — todo componente chama ao subir."""
    canal.exchange_declare(EXCHANGE_TAREFAS, exchange_type="direct", durable=True)
    canal.exchange_declare(EXCHANGE_EVENTOS, exchange_type="topic", durable=True)

    for runtime in Runtime:
        for afinidade in Afinidade:
            fila = nome_fila(runtime, afinidade)
            canal.queue_declare(fila, durable=True)
            canal.queue_bind(fila, EXCHANGE_TAREFAS, chave_roteamento(runtime, afinidade))


TIMEOUT_CONFIRMACAO_S = 10.0


class _PublicadorGarantido:
    """Transforma a publicação assíncrona do pika em uma chamada que ou garante, ou levanta.

    A API thread-safe do pika entrega confirmação e devolução por callback, no
    IOLoop. Submeter uma tarefa, porém, precisa ser síncrono: o cliente só pode
    receber um identificador depois de a tarefa estar realmente na fila.

    Um publish em voo por canal, serializado por lock. A vazão disso é baixa, e
    irrelevante: submissão é um ato humano, não um laço quente. Em troca, a
    correlação entre publicação e confirmação fica trivial em vez de virar um
    mapa de etiquetas de entrega.
    """

    def __init__(self, canal):
        self._canal = canal
        self._um_por_vez = threading.Lock()
        self._pronto = threading.Event()
        self._confirmada = False
        self._devolvida = False
        # Idempotente no pika 1.5, mas só acontece uma vez porque o
        # publicador é cacheado por canal.
        canal.confirm_delivery(self._ao_confirmar)
        canal.add_on_return_callback(self._ao_devolver)

    def _ao_devolver(self, *_args) -> None:
        # Basic.Return chega ANTES do Basic.Ack para mensagem não roteável, e
        # os dois vêm em ordem na mesma thread do IOLoop. Então quando o
        # evento abaixo é sinalizado, esta marca já está no lugar.
        self._devolvida = True

    def _ao_confirmar(self, frame) -> None:
        self._confirmada = isinstance(frame.method, pika.spec.Basic.Ack)
        self._pronto.set()

    def publicar(self, *, chave: str, corpo: bytes, propriedades, descricao: str) -> None:
        with self._um_por_vez:
            self._pronto.clear()
            self._confirmada = False
            self._devolvida = False

            self._canal.basic_publish(
                exchange=EXCHANGE_TAREFAS,
                routing_key=chave,
                body=corpo,
                properties=propriedades,
                # Sem isto, chave sem fila é descartada em silêncio e o broker
                # ainda assim confirma — confirmação significa "eu recebi",
                # não "eu roteei".
                mandatory=True,
            )

            if not self._pronto.wait(TIMEOUT_CONFIRMACAO_S):
                raise FalhaDePublicacao(
                    f"{descricao}: o broker não confirmou em {TIMEOUT_CONFIRMACAO_S:.0f}s"
                )
            if self._devolvida:
                raise FalhaDePublicacao(
                    f"{descricao}: a chave de roteamento '{chave}' não tem fila de destino; "
                    f"a tarefa seria aceita e descartada em silêncio"
                )
            if not self._confirmada:
                raise FalhaDePublicacao(f"{descricao}: o broker recusou a publicação")


def _publicador(canal) -> _PublicadorGarantido:
    """Um publicador por canal, criado na primeira publicação."""
    existente = getattr(canal, "_minigrid_publicador", None)
    if existente is None:
        existente = _PublicadorGarantido(canal)
        canal._minigrid_publicador = existente
    return existente


def publicar_tarefa(canal, descritor: DescritorTarefa, chave: str | None = None) -> None:
    """Publica a tarefa na fila durável correspondente ao seu runtime e afinidade.

    `chave` existe para o teste poder provar que uma chave sem fila falha. Em
    produção ela é sempre derivada do descritor.

    Levanta `FalhaDePublicacao` se o broker não confirmar, se recusar, ou se a
    mensagem não puder ser roteada. Os três casos importam igualmente: nenhum
    deles pode terminar com o cliente segurando um identificador de tarefa que
    nunca vai rodar.
    """
    destino = chave or chave_roteamento(descritor.runtime, descritor.afinidade)
    _publicador(canal).publicar(
        chave=destino,
        corpo=json.dumps(descritor.para_json(), ensure_ascii=False).encode(),
        propriedades=pika.BasicProperties(
            delivery_mode=pika.DeliveryMode.Persistent,
            content_type="application/json",
            message_id=descritor.id_tarefa,
        ),
        descricao=f"tarefa {descritor.id_tarefa}",
    )


def publicar_evento(canal, id_tarefa: str, estado: Estado, dados: dict) -> None:
    """Divulga uma mudança de estado em `tarefa.<id_tarefa>.<estado>`.

    Não é `mandatory` e não é persistente: evento sem assinante é situação
    normal. O estado autoritativo da tarefa vive no KV do Consul, escrito pelo
    coordenador a partir desta mesma exchange — a durabilidade está lá, não
    aqui.
    """
    carga = {
        "id_tarefa": id_tarefa,
        "estado": estado.value,
        "instante": datetime.now(UTC).isoformat(timespec="milliseconds"),
        **dados,
    }
    canal.basic_publish(
        exchange=EXCHANGE_EVENTOS,
        routing_key=f"tarefa.{id_tarefa}.{estado.value}",
        body=json.dumps(carga, ensure_ascii=False).encode(),
        properties=pika.BasicProperties(
            delivery_mode=pika.DeliveryMode.Transient,
            content_type="application/json",
        ),
    )


def publicar_chamada(canal, registro) -> None:
    """Divulga um registro de chamada interceptada.

    Vai pela MESMA exchange de eventos, com chave `chamada.<metodo>`. Isso
    existe por uma razão concreta: o painel é um PROCESSO SEPARADO do
    coordenador, então o registro em memória do interceptador do coordenador
    é invisível para ele. Sem esta publicação, a aba "chamadas interceptadas"
    do painel ficaria permanentemente vazia — e o requisito A pareceria não
    cumprido justamente onde ele seria demonstrado.

    Transiente e sem `mandatory`, como os eventos de estado: métrica perdida
    porque ninguém ouvia é irrelevante.
    """
    from dataclasses import asdict

    carga = asdict(registro)
    metodo_curto = str(carga.get("metodo", "")).split("/")[-1] or "desconhecido"
    canal.basic_publish(
        exchange=EXCHANGE_EVENTOS,
        routing_key=f"chamada.{metodo_curto}",
        body=json.dumps(carga, ensure_ascii=False).encode(),
        properties=pika.BasicProperties(
            delivery_mode=pika.DeliveryMode.Transient,
            content_type="application/json",
        ),
    )


def assinar_chamadas(canal, callback: Callable[[dict], None]) -> str:
    """Assina os registros de chamada. Devolve o nome da fila criada."""
    declaracao = canal.queue_declare(queue="", exclusive=True, auto_delete=True)
    fila = declaracao.method.queue
    canal.queue_bind(fila, EXCHANGE_EVENTOS, "chamada.#")

    def _entregar(_ch, _metodo, _propriedades, corpo):
        callback(json.loads(corpo))

    canal.basic_consume(queue=fila, on_message_callback=_entregar, auto_ack=True)
    return fila


def _evento_de_json(carga: dict) -> Evento:
    """Monta o `Evento` do domínio a partir da carga recebida.

    `progresso` chega como string (é assim que ele vive no checkpoint, por
    neutralidade de arquitetura) e sai como float, porque este objeto existe
    para ser exibido.
    """
    return Evento(
        id_tarefa=carga["id_tarefa"],
        estado=Estado(carga["estado"]),
        instante=carga.get("instante", ""),
        progresso=float(carga.get("progresso") or 0.0),
        trabalhador=carga.get("trabalhador", ""),
        arquitetura=carga.get("arquitetura", ""),
        detalhe=carga.get("detalhe", ""),
    )


class Confirmacao:
    """O que o trabalhador usa para dizer o que aconteceu com a mensagem.

    Encapsular `basic_ack` e `basic_nack` aqui não é cerimônia: `devolver_para_fila`
    é a primeira linha do primeiro gatilho de migração do requisito E, e o
    nome dela dizer exatamente isso é o que torna o código do trabalhador
    legível.
    """

    def __init__(self, canal, etiqueta_entrega: int):
        self._canal = canal
        self._etiqueta = etiqueta_entrega
        self.resolvida = False

    def confirmar(self) -> None:
        """A tarefa terminou — concluída ou falhada. Não reentregar."""
        if not self.resolvida:
            self._canal.basic_ack(self._etiqueta)
            self.resolvida = True

    def devolver_para_fila(self) -> None:
        """A tarefa não terminou aqui. Outro trabalhador a retoma do checkpoint."""
        if not self.resolvida:
            self._canal.basic_nack(self._etiqueta, requeue=True)
            self.resolvida = True


def registrar_consumo(
    canal,
    filas: list[str],
    callback: Callable[[DescritorTarefa, Confirmacao], None],
) -> list[str]:
    """Liga o consumo e devolve as etiquetas, SEM bloquear.

    Separado de `consumir_tarefas` porque quem desliga de forma ordenada
    precisa CANCELAR o consumo antes de devolver a tarefa em andamento. Sem
    essa ordem, o broker reentrega a mensagem ao próprio nó que está morrendo
    — ele é um consumidor ativo até o último instante — e a migração para
    outro trabalhador simplesmente não acontece.
    """
    canal.basic_qos(prefetch_count=1)

    def _entregar(ch, metodo, _propriedades, corpo):
        descritor = DescritorTarefa.de_json(json.loads(corpo))
        callback(descritor, Confirmacao(ch, metodo.delivery_tag))

    return [
        canal.basic_consume(queue=fila, on_message_callback=_entregar, auto_ack=False)
        for fila in filas
    ]


def cancelar_consumo(canal, etiquetas: list[str]) -> None:
    """Para de receber entregas. Idempotente e tolerante a canal já fechado."""
    for etiqueta in etiquetas:
        try:
            canal.basic_cancel(etiqueta)
        except Exception:  # noqa: BLE001 — encerrando; canal pode estar fechado
            pass


def consumir_tarefas(
    canal,
    filas: list[str],
    callback: Callable[[DescritorTarefa, Confirmacao], None],
    parar: threading.Event | None = None,
) -> None:
    """Consome as filas dadas e bloqueia até `parar` ser sinalizado.

    `prefetch=1` é o que faz um trabalhador pegar uma tarefa por vez: sem
    isso, o broker entregaria um lote e as tarefas ficariam presas a um nó que
    pode morrer, em vez de disponíveis a quem estiver livre.

    `parar` é como o tratador de SIGTERM encerra o consumo — o primeiro
    gatilho de migração do requisito E. Sem ele, o desligamento ordenado não
    teria por onde começar.
    """
    fim = parar if parar is not None else threading.Event()
    etiquetas = registrar_consumo(canal, filas, callback)

    # As entregas chegam por callback na thread do IOLoop; esta thread só
    # precisa não sair. É por isso que não há `start_consuming` aqui.
    fim.wait()
    cancelar_consumo(canal, etiquetas)


def assinar_eventos(canal, padrao: str, callback: Callable[[Evento], None]) -> str:
    """Assina os eventos que casam com `padrao` e devolve o nome da fila criada.

    A fila é exclusiva e `auto_delete`: existe enquanto o assinante existir, e
    desaparece com ele. É o que permite N assinantes do mesmo evento sem
    ninguém configurar nada — cada painel aberto e cada `Acompanhar` de cliente
    cria a sua.
    """
    declaracao = canal.queue_declare(queue="", exclusive=True, auto_delete=True)
    fila = declaracao.method.queue
    canal.queue_bind(fila, EXCHANGE_EVENTOS, padrao)

    def _entregar(_ch, _metodo, _propriedades, corpo):
        callback(_evento_de_json(json.loads(corpo)))

    canal.basic_consume(queue=fila, on_message_callback=_entregar, auto_ack=True)
    return fila
