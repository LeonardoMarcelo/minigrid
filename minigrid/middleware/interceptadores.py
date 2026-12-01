"""Interceptadores de chamadas do middleware (requisito A do enunciado).

O enunciado pede "pelo menos um interceptador, que capture todas as chamadas
para registrar tempo de resposta e origem". Duas palavras carregam o peso:

TODAS — a captura está na FRONTEIRA do gRPC, não espalhada método por método.
    Um método novo no `.proto` passa a ser medido sem ninguém lembrar de
    instrumentá-lo. É isso que diferencia um interceptador de um decorador
    aplicado à mão, e é o conceito de middleware adaptável que o enunciado
    quer exercitar: comportamento transversal acrescentado sem tocar na
    lógica de negócio.

ORIGEM — quem chamou, vindo de `context.peer()`. Em um sistema distribuído
    "quanto tempo levou" sem "para quem" é metade da informação.

Há interceptador nos DOIS lados, e os números são diferentes de propósito: o
servidor mede o processamento, o cliente mede processamento mais rede. A
diferença entre os dois é o custo da distribuição, que é precisamente o que um
relatório de sistemas distribuídos quer poder mostrar com número.
"""

import json
import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import grpc

registrador = logging.getLogger("minigrid.chamadas")


@dataclass(frozen=True)
class RegistroChamada:
    """Uma chamada observada na fronteira do middleware."""

    metodo: str
    origem: str
    instante: str
    duracao_ms: float
    codigo: str
    id_tarefa: str | None


class RegistroChamadas:
    """Memória circular das últimas chamadas, segura entre threads.

    Circular e não ilimitada: o painel fica aberto por horas durante a
    demonstração, e uma lista que cresce sem fim viraria vazamento de memória
    em um contêiner com teto de 512 MB.

    O lock existe porque o servidor gRPC atende em pool de threads — várias
    chamadas terminam ao mesmo tempo, e `deque` com `maxlen` é atômico para
    `append` mas não para a leitura consistente de `ultimas`.
    """

    def __init__(self, capacidade: int = 200, ao_registrar=None):
        self._itens: deque[RegistroChamada] = deque(maxlen=capacidade)
        self._lock = threading.Lock()
        # Gancho opcional: o coordenador o usa para PUBLICAR cada registro,
        # porque o painel roda em outro processo e não enxerga esta memória.
        self._ao_registrar = ao_registrar

    def adicionar(self, registro: RegistroChamada) -> None:
        with self._lock:
            self._itens.append(registro)
        if self._ao_registrar is not None:
            try:
                self._ao_registrar(registro)
            except Exception:  # noqa: BLE001
                # Publicar métrica nunca pode derrubar a chamada que ela mede.
                registrador.debug("falha ao divulgar registro de chamada", exc_info=True)
        # Também em log estruturado: o painel mostra as últimas, o log guarda
        # todas, e é dele que sai a evidência para o relatório.
        registrador.info(json.dumps(asdict(registro), ensure_ascii=False))

    def ultimas(self, n: int = 100) -> list[RegistroChamada]:
        """Do mais antigo para o mais novo, no máximo `n`."""
        with self._lock:
            itens = list(self._itens)
        return itens[-n:]


def _agora() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _id_tarefa_de(pedido) -> str | None:
    """Extrai `id_tarefa` do pedido, quando ele tem um.

    `Submeter` não tem (o id ainda não existe), `ConsultarEstado` tem. Ler por
    `getattr` em vez de por tipo mantém o interceptador ignorante do contrato:
    um método novo funciona sem mudança aqui.
    """
    return getattr(pedido, "id_tarefa", None) or None


class InterceptadorServidor(grpc.ServerInterceptor):
    """Mede toda chamada que chega ao coordenador, inclusive as que falham."""

    def __init__(self, registro: RegistroChamadas):
        self._registro = registro

    def intercept_service(self, continuation, handler_call_details):
        manipulador = continuation(handler_call_details)
        if manipulador is None:
            return None

        metodo = handler_call_details.method
        registro = self._registro

        def _registrar(pedido, contexto, inicio: float, codigo: str) -> None:
            # O CONTEXTO tem precedência sobre a exceção, e não o contrário.
            # `contexto.abort(NOT_FOUND)` levanta uma exceção interna do gRPC
            # que não é `RpcError`, então um `except` genérico a classificaria
            # como INTERNAL e o registro mentiria sobre o motivo da falha.
            do_contexto = getattr(contexto, "code", lambda: None)()
            if do_contexto not in (None, grpc.StatusCode.OK):
                codigo = getattr(do_contexto, "name", str(do_contexto))
            registro.adicionar(
                RegistroChamada(
                    metodo=metodo,
                    origem=contexto.peer(),
                    instante=_agora(),
                    duracao_ms=(time.perf_counter() - inicio) * 1000,
                    codigo=codigo,
                    id_tarefa=_id_tarefa_de(pedido),
                )
            )

        def _medir_fluxo(executar, pedido, contexto):
            """Mede um server-streaming SEM consumi-lo.

            A primeira versão fazia `list()` no gerador para poder medir a
            chamada inteira. Era um defeito grave disfarçado de medição: o
            cliente não receberia evento nenhum até o fluxo TERMINAR, o que
            anula o propósito do `Acompanhar` (acompanhar em tempo real) e
            pendura para sempre quando o estado terminal não chega. O
            interceptador repassa cada item na hora e registra ao fim.
            """
            inicio = time.perf_counter()
            codigo = "OK"
            try:
                yield from executar(pedido, contexto)
            except grpc.RpcError as erro:
                estado = getattr(erro, "code", lambda: None)()
                codigo = getattr(estado, "name", "ERRO")
                raise
            except Exception:
                codigo = "INTERNAL"
                raise
            finally:
                _registrar(pedido, contexto, inicio, codigo)

        def _medir(executar, pedido, contexto, e_fluxo: bool):
            inicio = time.perf_counter()
            codigo = "OK"
            try:
                return executar(pedido, contexto)
            except grpc.RpcError as erro:
                codigo = getattr(erro, "code", lambda: None)() or "ERRO"
                codigo = codigo.name if hasattr(codigo, "name") else str(codigo)
                raise
            except Exception:
                codigo = "INTERNAL"
                raise
            finally:
                _registrar(pedido, contexto, inicio, codigo)

        if manipulador.unary_unary:
            return grpc.unary_unary_rpc_method_handler(
                lambda pedido, contexto: _medir(
                    manipulador.unary_unary, pedido, contexto, e_fluxo=False
                ),
                request_deserializer=manipulador.request_deserializer,
                response_serializer=manipulador.response_serializer,
            )
        if manipulador.unary_stream:
            return grpc.unary_stream_rpc_method_handler(
                lambda pedido, contexto: _medir_fluxo(manipulador.unary_stream, pedido, contexto),
                request_deserializer=manipulador.request_deserializer,
                response_serializer=manipulador.response_serializer,
            )
        return manipulador


class InterceptadorCliente(grpc.UnaryUnaryClientInterceptor, grpc.UnaryStreamClientInterceptor):
    """Mede do lado de quem chama: processamento mais rede."""

    def __init__(self, registro: RegistroChamadas, origem: str = "cliente-local"):
        self._registro = registro
        self._origem = origem

    def _registrar(self, detalhes, pedido, inicio: float, codigo: str) -> None:
        self._registro.adicionar(
            RegistroChamada(
                metodo=detalhes.method,
                origem=self._origem,
                instante=_agora(),
                duracao_ms=(time.perf_counter() - inicio) * 1000,
                codigo=codigo,
                id_tarefa=_id_tarefa_de(pedido),
            )
        )

    def _medir_fluxo(self, continuation, detalhes, pedido):
        """Mede um server-streaming do lado do cliente SEM consumi-lo.

        O interceptador de servidor já tinha esta correção; este ficou com o
        `list()` da primeira versão, e é justamente ESTE que a fachada instala.
        O efeito era o pior possível: `acompanhar` não entregava evento nenhum
        até a tarefa TERMINAR — a saída progressiva que o cliente promete não
        existia, o `migrada` só acendia depois do fim, e um fluxo cujo estado
        terminal nunca chegasse pendurava para sempre sem nada na tela.

        Medir uma coisa não pode mudar a coisa medida.
        """
        inicio = time.perf_counter()
        codigo = "OK"
        try:
            yield from continuation(detalhes, pedido)
        except grpc.RpcError as erro:
            estado = getattr(erro, "code", lambda: None)()
            codigo = getattr(estado, "name", "ERRO")
            raise
        except Exception:
            codigo = "INTERNAL"
            raise
        finally:
            self._registrar(detalhes, pedido, inicio, codigo)

    def _medir(self, continuation, detalhes, pedido):
        inicio = time.perf_counter()
        codigo = "OK"
        try:
            resposta = continuation(detalhes, pedido)
            # Chamada unária devolve um futuro; `exception()` força a espera e
            # é onde um erro do servidor aparece.
            erro = resposta.exception()
            if erro is not None:
                estado = getattr(resposta, "code", lambda: None)()
                codigo = getattr(estado, "name", "ERRO")
            return resposta
        except grpc.RpcError as erro:
            estado = getattr(erro, "code", lambda: None)()
            codigo = getattr(estado, "name", "ERRO")
            raise
        except Exception:
            codigo = "INTERNAL"
            raise
        finally:
            self._registrar(detalhes, pedido, inicio, codigo)

    def intercept_unary_unary(self, continuation, client_call_details, request):
        return self._medir(continuation, client_call_details, request)

    def intercept_unary_stream(self, continuation, client_call_details, request):
        return self._medir_fluxo(continuation, client_call_details, request)
