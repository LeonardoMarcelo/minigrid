"""Servidor gRPC do coordenador — a face do middleware (requisitos A e B).

É o único componente que o cliente chama, e o que ele expõe é deliberadamente
pobre: submeter, consultar, obter resultado, acompanhar. Nenhuma operação
aceita ou devolve endereço de trabalhador, e nenhuma informa quantos
trabalhadores existem para efeito de decisão. `ListarTrabalhadores` existe só
para o painel.

Duas assimetrias importantes no desenho:

SÓ O LÍDER ATENDE. As duas réplicas escutam gRPC, mas a que não detém o lock
    recusa com `FAILED_PRECONDITION` e o endereço de quem manda. Ela não
    atende "para ajudar": duas réplicas escalonando a mesma fila duplicariam
    trabalho. Recusar informando para onde ir é o que torna a troca de líder
    invisível à aplicação — o SDK do cliente reage à recusa e repete.

AS DUAS MATERIALIZAM ESTADO. Ambas assinam a exchange de eventos e escrevem o
    estado das tarefas no KV do Consul, mesmo a que não é líder. É isso que faz
    a eleição ser útil: quando o standby assume, ele já tem todo o estado na
    mão e continua de onde o anterior parou, sem perder tarefa.
"""

import json
import queue
import uuid

import grpc

from minigrid.api_gerada import minigrid_pb2, minigrid_pb2_grpc
from minigrid.coordenador.eleicao import Eleicao
from minigrid.middleware import mensageria
from minigrid.middleware.blobs import ArmazemBlobs, BlobNaoEncontrado, UriInvalida
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import NOME_SERVICO_TRABALHADOR
from minigrid.middleware.interceptadores import RegistroChamadas
from minigrid.tipos import (
    Afinidade,
    DescritorTarefa,
    Estado,
    Runtime,
)

ESTADOS_TERMINAIS = (Estado.CONCLUIDA, Estado.FALHOU)

# Mapeia os literais do domínio para o enum do protobuf. Os dois existem
# porque um atravessa a rede e o outro vive em memória; há teste comparando
# os conjuntos, em tests/test_contrato.py.
_PARA_PROTO = {
    Estado.RECEBIDA: minigrid_pb2.RECEBIDA,
    Estado.EM_EXECUCAO: minigrid_pb2.EM_EXECUCAO,
    Estado.CONCLUIDA: minigrid_pb2.CONCLUIDA,
    Estado.MIGRADA: minigrid_pb2.MIGRADA,
    Estado.FALHOU: minigrid_pb2.FALHOU,
}


def chave_estado(id_tarefa: str) -> str:
    return f"minigrid/tarefas/{id_tarefa}/estado"


def chave_metadados(id_tarefa: str) -> str:
    return f"minigrid/tarefas/{id_tarefa}/metadados"


class ServicoMiniGrid(minigrid_pb2_grpc.MiniGridServicer):
    """Implementa as cinco operações do contrato."""

    def __init__(
        self,
        consul: ClienteConsul,
        conexao,
        armazem: ArmazemBlobs,
        registro_chamadas: RegistroChamadas,
        eleicao: Eleicao,
    ):
        self._consul = consul
        # A CONEXÃO, e não um canal pronto: `Acompanhar` precisa abrir um canal
        # próprio por assinatura, e o `Channel` da API thread-safe do pika não
        # expõe a conexão de volta. Receber a conexão evita o acoplamento
        # invertido e deixa claro quem é dono do quê.
        self._conexao = conexao
        self._canal = conexao.channel()
        self._armazem = armazem
        self._chamadas = registro_chamadas
        self._eleicao = eleicao

    # -- guarda de liderança ----------------------------------------------

    def _exigir_lideranca(self, contexto) -> None:
        """Recusa a chamada se esta réplica não é a líder, dizendo para onde ir."""
        if self._eleicao.sou_lider():
            return
        lider = self._eleicao.endereco_lider()
        contexto.abort(
            grpc.StatusCode.FAILED_PRECONDITION,
            f"esta réplica não é a líder; o líder atual é {lider or 'desconhecido'}",
        )

    # -- as cinco operações ------------------------------------------------

    def Submeter(self, pedido, contexto):
        """Assíncrona: publica na fila durável e devolve o id na hora."""
        self._exigir_lideranca(contexto)

        id_tarefa = uuid.uuid4().hex[:12]
        try:
            descritor = DescritorTarefa(
                id_tarefa=id_tarefa,
                runtime=Runtime(pedido.runtime or "python"),
                afinidade=Afinidade(pedido.afinidade or "qualquer"),
                codigo=pedido.codigo,
                ponto_de_entrada=pedido.ponto_de_entrada or "executar",
                entrada=json.loads(pedido.entrada_json) if pedido.entrada_json else {},
            )
        except (ValueError, json.JSONDecodeError) as erro:
            contexto.abort(grpc.StatusCode.INVALID_ARGUMENT, f"pedido inválido: {erro}")

        self._consul.kv_escrever(
            chave_metadados(id_tarefa),
            {
                "id_tarefa": id_tarefa,
                "runtime": descritor.runtime.value,
                "afinidade": descritor.afinidade.value,
                "tentativas": 0,
            },
        )
        # O estado `recebida` é gravado AQUI, de forma síncrona, e não deixado
        # para o materializador. O materializador é assíncrono: havia uma
        # janela em que o cliente já tinha o identificador na mão e
        # `ConsultarEstado` respondia NOT_FOUND — o sistema negando uma tarefa
        # que ele acabou de aceitar.
        #
        # E é gravado ANTES de publicar, não depois. A versão anterior
        # publicava primeiro, com a justificativa de não divulgar estado de uma
        # tarefa que talvez não tivesse entrado na fila. A justificativa estava
        # certa e o efeito era pior: entre a publicação e esta escrita, um
        # trabalhador ocioso podia consumir a mensagem, terminar uma tarefa
        # curta e publicar `concluida`; o materializador gravava `concluida`; e
        # então ESTA linha punha `recebida` por cima. Como nenhum evento vem
        # depois, a tarefa ficava `recebida` para sempre — `ConsultarEstado`
        # mentindo e `Acompanhar` pendurado esperando um fim que já passou.
        #
        # O caso que a ordem antiga protegia é resolvido pela limpeza abaixo:
        # se a publicação falhar, o estado divulgado é apagado antes de o erro
        # chegar ao cliente.
        self._consul.kv_escrever(
            chave_estado(id_tarefa),
            {
                "estado": Estado.RECEBIDA.value,
                "progresso": 0.0,
                "trabalhador": "",
                "arquitetura": "",
                "detalhe": "",
            },
        )

        try:
            mensageria.publicar_tarefa(self._canal, descritor)
        except Exception:
            # Não deixar para trás uma tarefa "recebida" que nunca existiu na
            # fila: ela ficaria parada no painel para sempre, sem nada para
            # executá-la, e `Acompanhar` penduraria.
            for chave in (chave_estado(id_tarefa), chave_metadados(id_tarefa)):
                try:
                    self._consul.kv_remover(chave)
                except Exception:  # noqa: BLE001
                    pass
            raise

        mensageria.publicar_evento(self._canal, id_tarefa, Estado.RECEBIDA, {})

        return minigrid_pb2.RespostaSubmissao(id_tarefa=id_tarefa)

    def ConsultarEstado(self, pedido, contexto):
        self._exigir_lideranca(contexto)
        registro = self._consul.kv_ler(chave_estado(pedido.id_tarefa))
        if not isinstance(registro, dict):
            contexto.abort(grpc.StatusCode.NOT_FOUND, f"tarefa {pedido.id_tarefa} não existe")
        return minigrid_pb2.EstadoTarefa(
            id_tarefa=pedido.id_tarefa,
            estado=_PARA_PROTO[Estado(registro["estado"])],
            progresso=float(registro.get("progresso") or 0.0),
            trabalhador=registro.get("trabalhador", ""),
            arquitetura=registro.get("arquitetura", ""),
            detalhe=registro.get("detalhe", ""),
        )

    def _ler_resultado(self, uri: str) -> bytes:
        """Resolve a URI do resultado, qualquer que seja o runtime que a gravou.

        Dois esquemas, por um motivo concreto: o trabalhador Python tem cliente
        S3 e grava no armazém de blobs; o trabalhador JVM fala só HTTP com o
        Consul e grava no KV. Fazer o worker JVM carregar um SDK de S3 para
        gravar um JSON de 200 bytes seria caro e desnecessário — resolver os
        dois aqui é mais honesto, e deixa `ObterResultado` sem precisar saber
        quem executou, que era a promessa original.

        `consul://` carrega o caminho da chave: `consul://minigrid/tarefas/X/...`
        """
        if uri.startswith("consul://"):
            chave = uri[len("consul://") :]
            valor = self._consul.kv_ler(chave)
            if valor is None:
                raise BlobNaoEncontrado(f"chave {chave!r} não existe no KV")
            return json.dumps(valor, ensure_ascii=False).encode()
        return self._armazem.ler(uri)

    def ObterResultado(self, pedido, contexto):
        self._exigir_lideranca(contexto)
        metadados = self._consul.kv_ler(chave_metadados(pedido.id_tarefa))
        if not isinstance(metadados, dict):
            contexto.abort(grpc.StatusCode.NOT_FOUND, f"tarefa {pedido.id_tarefa} não existe")

        uri = metadados.get("uri_resultado")
        if not uri:
            # Antes isto devolvia sucesso com conteúdo vazio, o que é
            # indistinguível de "o resultado É vazio": o cliente gravava um
            # arquivo de zero byte e anunciava "0 bytes gravados" para uma
            # tarefa que estava só no meio da execução.
            estado = (self._consul.kv_ler(chave_estado(pedido.id_tarefa)) or {}).get("estado", "?")
            contexto.abort(
                grpc.StatusCode.NOT_FOUND,
                f"tarefa {pedido.id_tarefa} ainda não tem resultado (estado: {estado})",
            )

        try:
            conteudo = self._ler_resultado(uri)
        except BlobNaoEncontrado:
            contexto.abort(
                grpc.StatusCode.NOT_FOUND,
                f"tarefa {pedido.id_tarefa} não tem resultado gravado ainda",
            )
        except UriInvalida as erro:
            # Vazava como UNKNOWN e derrubava a chamada: era assim que o
            # resultado de toda tarefa JVM morria, porque o worker JVM
            # publicava JSON cru onde se esperava uma URI.
            contexto.abort(
                grpc.StatusCode.INTERNAL,
                f"tarefa {pedido.id_tarefa} tem URI de resultado inválida: {erro}",
            )
        return minigrid_pb2.ResultadoTarefa(
            id_tarefa=pedido.id_tarefa,
            conteudo=conteudo,
            tipo_conteudo=metadados.get("tipo_conteudo", "application/json"),
            resultado_json=json.dumps(metadados.get("resultado", {}), ensure_ascii=False),
        )

    def Acompanhar(self, pedido, contexto):
        """Notificação por fluxo: empurra cada mudança até o estado terminal.

        Cada chamada abre a própria assinatura na exchange de eventos, com
        fila exclusiva. É o que permite vários clientes acompanharem a MESMA
        tarefa ao mesmo tempo, que é o ponto do modelo de publicação e
        assinatura do requisito C.
        """
        self._exigir_lideranca(contexto)
        id_tarefa = pedido.id_tarefa

        recebidos: queue.Queue = queue.Queue()
        canal_proprio = self._conexao.channel()
        mensageria.assinar_eventos(canal_proprio, f"tarefa.{id_tarefa}.#", recebidos.put)

        try:
            # Estado já materializado, para quem chega depois do começo não
            # ficar esperando um evento que já passou.
            atual = self._consul.kv_ler(chave_estado(id_tarefa))

            if not isinstance(atual, dict):
                # Tarefa que não existe: antes caía no laço abaixo e o fluxo
                # pendurava PARA SEMPRE. Um dígito errado no identificador
                # deixava o comando parado, sem saída e sem erro, até Ctrl-C.
                # `ConsultarEstado` já abortava NOT_FOUND no mesmo caso; aqui a
                # incoerência custava o travamento.
                contexto.abort(grpc.StatusCode.NOT_FOUND, f"tarefa {id_tarefa} não existe")

            if Estado(atual["estado"]) in ESTADOS_TERMINAIS:
                yield self._evento_proto(id_tarefa, atual)
                return

            # Estado NÃO terminal também é emitido de imediato, e isto não é
            # luxo: com checkpoints espaçados, quem abre o acompanhamento no
            # meio ficava olhando tela vazia por minutos, sem saber se a tarefa
            # existia, se havia parado, ou se o comando tinha falhado.
            yield self._evento_proto(id_tarefa, atual)

            while contexto.is_active():
                try:
                    evento = recebidos.get(timeout=1.0)
                except queue.Empty:
                    continue
                yield minigrid_pb2.EventoTarefa(
                    id_tarefa=evento.id_tarefa,
                    estado=_PARA_PROTO[evento.estado],
                    instante=evento.instante,
                    progresso=evento.progresso,
                    trabalhador=evento.trabalhador,
                    arquitetura=evento.arquitetura,
                    detalhe=evento.detalhe,
                )
                if evento.estado in ESTADOS_TERMINAIS:
                    return
        finally:
            # A fila é exclusiva e `auto_delete`: fechar o canal a remove, e o
            # broker não acumula fila órfã por cliente que desistiu.
            try:
                canal_proprio.close()
            except Exception:  # noqa: BLE001
                pass

    def _evento_proto(self, id_tarefa: str, registro: dict):
        return minigrid_pb2.EventoTarefa(
            id_tarefa=id_tarefa,
            estado=_PARA_PROTO[Estado(registro["estado"])],
            instante=registro.get("instante", ""),
            progresso=float(registro.get("progresso") or 0.0),
            trabalhador=registro.get("trabalhador", ""),
            arquitetura=registro.get("arquitetura", ""),
            detalhe=registro.get("detalhe", ""),
        )

    def ListarTrabalhadores(self, pedido, contexto):
        """Só para o painel. A aplicação não usa isto para decidir nada."""
        trabalhadores = []
        for instancia in self._consul.servicos_saudaveis(NOME_SERVICO_TRABALHADOR):
            servico = instancia["Service"]
            meta = servico.get("Meta") or {}
            trabalhadores.append(
                minigrid_pb2.Trabalhador(
                    id=servico["ID"],
                    arquitetura=meta.get("arquitetura", ""),
                    ambiente=meta.get("ambiente", ""),
                    # `Meta` do Consul só aceita string, então a lista de
                    # runtimes viaja separada por vírgula. Esta é a única
                    # conversão de tipo entre o serviço de nomes e o contrato.
                    runtimes=[r for r in meta.get("runtimes", "").split(",") if r],
                    situacao="passing",
                )
            )
        return minigrid_pb2.ListaTrabalhadores(trabalhadores=trabalhadores)
