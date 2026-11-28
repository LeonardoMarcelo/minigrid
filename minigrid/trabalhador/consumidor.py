"""O trabalhador: consome tarefas, executa e divulga estado (requisitos C, D, E).

É aqui que os três gatilhos de migração do requisito E viram código. Vale
entender por que são três e não um, porque cada um cobre uma falha diferente:

1. DESLIGAMENTO ORDENADO (SIGTERM). O trabalhador sabe que vai morrer. Salva
   checkpoint, publica `migrada`, devolve a mensagem à fila e sai. A tarefa é
   retomada em segundos.

2. MORTE ABRUPTA (`docker kill`). Não há código aqui para isso, e é o ponto:
   o canal AMQP cai com o processo, o RabbitMQ reenfileira a mensagem não
   confirmada sozinho, e o Consul remove o nó pelo TTL. O que falta é alguém
   PUBLICAR o `migrada`, e quem faz isso é o vigia do coordenador.

3. SOBRECARGA. Condição, não evento. O detector é consultado entre blocos, e
   quando dá positivo a tarefa é devolvida com o checkpoint — o nó ocioso a
   pega e termina mais rápido.

A ARQUITETURA DE THREADS importa e não é acidental. As entregas AMQP chegam na
thread do IOLoop do pika, que precisa devolver o controle rápido; e o limite de
tempo da tarefa usa SIGALRM, que o Python só entrega à thread principal. Então
a entrega apenas ENFILEIRA a tarefa, e a thread principal a executa. As duas
restrições apontam para o mesmo desenho.
"""

import logging
import pathlib
import queue
import tempfile
import threading
from dataclasses import replace

from minigrid.middleware import mensageria
from minigrid.middleware.blobs import ArmazemBlobs
from minigrid.middleware.checkpoints import RepositorioCheckpoints
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.wrapper_cli import SERVICO_IMAGEM_CONVERT
from minigrid.tipos import (
    Afinidade,
    DescritorTarefa,
    Estado,
    PedidoDeMigracao,
    Runtime,
    TarefaFalhou,
)
from minigrid.trabalhador.executor import executar_tarefa
from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

registrador = logging.getLogger("minigrid.trabalhador")


class Trabalhador:
    """Consome filas de tarefa, executa, e divulga cada mudança de estado."""

    def __init__(
        self,
        consul: ClienteConsul,
        conexao,
        armazem: ArmazemBlobs,
        identidade: dict,
        limite_tarefa_s: int = 300,
        detector: DetectorSobrecarga | None = None,
        executor=executar_tarefa,
    ):
        self._consul = consul
        self._conexao = conexao
        self._canal = conexao.channel()
        self._armazem = armazem
        self.identidade = identidade
        self.id = identidade["id"]
        self.arquitetura = identidade["arquitetura"]
        self._limite = limite_tarefa_s
        self._detector = detector or DetectorSobrecarga()
        # O executor é injetado em vez de importado direto para que o teste
        # possa substituí-lo sem monkeypatch. Monkeypatch de atributo de
        # módulo não sobrevive a dois testes rodando threads ao mesmo tempo:
        # o `finally` de um restaura o original no meio do outro.
        self._executor = executor
        self._checkpoints = RepositorioCheckpoints(consul)

        self._pendentes: queue.Queue = queue.Queue()
        self._parar = threading.Event()
        # A tarefa em andamento e seu último checkpoint, para o tratador de
        # SIGTERM poder devolvê-la sem precisar de estado global.
        self._etiquetas: list[str] = []
        self._em_andamento: tuple[DescritorTarefa, object] | None = None
        self._ultimo_estado: dict = {}
        self._ultimo_progresso = "0.00"

    # -- quais filas este nó atende ---------------------------------------

    def filas(self) -> list[str]:
        """As filas correspondentes aos runtimes deste nó e à sua arquitetura.

        Um trabalhador consome `qualquer` (o caso normal) e a fila da sua
        própria arquitetura. Não consome a dos OUTROS: uma tarefa marcada
        `arm64` tem de esperar um nó ARM, e é essa espera que demonstra o
        desacoplamento no tempo do requisito C.
        """
        runtimes = [Runtime(r) for r in self.identidade["runtimes"] if r]
        minha = Afinidade.ARM64 if self.arquitetura == "aarch64" else Afinidade.AMD64
        return [
            mensageria.nome_fila(runtime, afinidade)
            for runtime in runtimes
            for afinidade in (Afinidade.QUALQUER, minha)
        ]

    # -- o ciclo de uma tarefa --------------------------------------------

    def _publicar(self, id_tarefa: str, estado: Estado, **dados) -> None:
        mensageria.publicar_evento(
            self._canal,
            id_tarefa,
            estado,
            {
                "trabalhador": self.id,
                "arquitetura": self.arquitetura,
                **dados,
            },
        )

    def _salvar_checkpoint(self, id_tarefa: str):
        """Fabrica o `salvar` que a tarefa recebe.

        Além de gravar, é aqui que a sobrecarga é verificada: entre blocos é o
        único momento em que interromper a tarefa é seguro, porque o
        checkpoint acabou de ser persistido.
        """

        def salvar(estado: dict, progresso: str) -> None:
            self._checkpoints.salvar(id_tarefa, estado, progresso, self.id, self.arquitetura)
            self._ultimo_estado, self._ultimo_progresso = estado, progresso
            self._publicar(id_tarefa, Estado.EM_EXECUCAO, progresso=progresso)

            if self._detector.sobrecarregado():
                raise PedidoDeMigracao(f"carga por CPU acima de {self._detector.limiar}")

        return salvar

    def _resolver_entrada(self, descritor: DescritorTarefa) -> dict:
        """Materializa a entrada da tarefa, baixando do armazém se preciso.

        Entrada pequena viaja na própria mensagem. Entrada GRANDE — uma imagem,
        um lote — viaja por referência: o descritor traz `{"uri": "s3://..."}`
        e quem executa baixa o conteúdo.

        É aqui que o requisito E encosta no concreto. O trabalhador que assume
        uma tarefa MIGRADA não herda arquivo nenhum do anterior: ele rebaixa a
        entrada por esta URI, no seu próprio diretório. Sem este caminho, a
        afirmação de que "os dados de entrada são reestabelecidos no destino"
        seria só uma frase no relatório.
        """
        entrada = dict(descritor.entrada)
        uri = entrada.get("uri")
        if not uri:
            return entrada

        conteudo = self._armazem.ler(uri)
        destino = pathlib.Path(tempfile.mkdtemp(prefix=f"minigrid-entrada-{descritor.id_tarefa}-"))
        arquivo = destino / entrada.get("nome_arquivo", "entrada.bin")
        arquivo.write_bytes(conteudo)

        entrada["caminho_local"] = str(arquivo)
        entrada["pasta"] = str(destino)
        registrador.info(
            "tarefa %s: %d bytes rebaixados de %s para %s",
            descritor.id_tarefa,
            len(conteudo),
            uri,
            arquivo,
        )
        return entrada

    def _executar(self, descritor: DescritorTarefa, confirmacao) -> None:
        id_tarefa = descritor.id_tarefa
        self._em_andamento = (descritor, confirmacao)
        self._ultimo_estado, self._ultimo_progresso = {}, "0.00"

        checkpoint = self._checkpoints.carregar(id_tarefa)
        if checkpoint is not None:
            registrador.info(
                "tarefa %s retomada de %s (escrito por %s em %s)",
                id_tarefa,
                checkpoint.progresso,
                checkpoint.trabalhador,
                checkpoint.arquitetura,
            )
            self._ultimo_estado = checkpoint.estado
            self._ultimo_progresso = checkpoint.progresso

        self._publicar(id_tarefa, Estado.EM_EXECUCAO, progresso=self._ultimo_progresso)

        try:
            # A entrada pode ser uma referência ao armazém; materializar antes
            # de executar é o que torna a tarefa independente de quem a rodou
            # da última vez.
            descritor = replace(descritor, entrada=self._resolver_entrada(descritor))
            resultado = self._executor(
                descritor,
                checkpoint.estado if checkpoint else None,
                self._salvar_checkpoint(id_tarefa),
                limite_segundos=self._limite,
            )
        except PedidoDeMigracao as pedido:
            self.devolver_em_andamento(str(pedido))
            return
        except TarefaFalhou as erro:
            # Falha de CÓDIGO não se resolve reentregando: a mensagem é
            # confirmada para a tarefa não voltar à fila e morrer em laço.
            registrador.warning("tarefa %s falhou: %s", id_tarefa, erro)
            self._publicar(id_tarefa, Estado.FALHOU, detalhe=str(erro))
            confirmacao.confirmar()
            self._checkpoints.remover(id_tarefa)
            self._em_andamento = None
            return

        self._concluir(descritor, confirmacao, resultado)

    def _concluir(self, descritor, confirmacao, resultado: dict) -> None:
        import json

        id_tarefa = descritor.id_tarefa

        # Quem já DEVOLVEU a tarefa não pode declarar que a concluiu.
        #
        # O cenário: o SIGTERM chega de outra thread, `devolver_em_andamento`
        # publica `migrada` e faz o `nack` — mas nada interrompe o cálculo em
        # curso, que segue até o fim e cairia aqui. O resultado seria um
        # `concluida` assinado por um nó que entregou o trabalho, enquanto o
        # nó de destino também o conclui: dois eventos de conclusão para a
        # mesma tarefa, e o painel atribuindo-a a quem desistiu.
        #
        # A escrita do resultado é idempotente, então não há corrupção. O que
        # há é uma mentira no histórico, e ela custa a leitura da demonstração.
        if confirmacao.resolvida:
            registrador.info(
                "tarefa %s terminou aqui, mas já havia sido devolvida: "
                "o resultado é descartado e quem a retomou é que a conclui",
                id_tarefa,
            )
            self._em_andamento = None
            return
        # Caminho FIXO derivado só do identificador: é isso que faz a
        # reentrega da mesma tarefa sobrescrever em vez de duplicar, e é por
        # isso que o sistema tolera a entrega "ao menos uma vez" do broker
        # sem precisar de deduplicação.
        uri = self._armazem.gravar(
            f"resultados/{id_tarefa}",
            json.dumps(resultado, ensure_ascii=False).encode(),
            "application/json",
        )
        self._publicar(id_tarefa, Estado.CONCLUIDA, progresso="1.00", detalhe=uri)
        confirmacao.confirmar()
        self._checkpoints.remover(id_tarefa)
        self._em_andamento = None
        registrador.info("tarefa %s concluída em %s", id_tarefa, uri)

    def devolver_em_andamento(self, motivo: str) -> None:
        """Devolve a tarefa corrente à fila, com o checkpoint. Gatilhos 1 e 3.

        O checkpoint já está gravado — `salvar` o persistiu antes de qualquer
        decisão de migrar. Aqui só se publica o `migrada` e se devolve a
        mensagem; quem pegar carrega o checkpoint e continua.
        """
        if self._em_andamento is None:
            return
        descritor, confirmacao = self._em_andamento
        registrador.info("devolvendo tarefa %s à fila: %s", descritor.id_tarefa, motivo)
        self._publicar(
            descritor.id_tarefa,
            Estado.MIGRADA,
            progresso=self._ultimo_progresso,
            detalhe=motivo,
        )
        confirmacao.devolver_para_fila()
        self._em_andamento = None

    # -- laço principal ----------------------------------------------------

    def iniciar(self) -> None:
        """Consome e executa até `parar()`. Bloqueia a thread principal.

        A thread principal é obrigatória: `executar_tarefa` depende de SIGALRM
        para o limite de tempo.
        """
        mensageria.declarar_topologia(self._canal)
        filas = self.filas()
        registrador.info("trabalhador %s consumindo %s", self.id, filas)

        # Registro direto, para esta classe ser dona das etiquetas: só assim
        # `parar()` consegue cancelar o consumo ANTES de devolver a tarefa.
        self._etiquetas = mensageria.registrar_consumo(self._canal, filas, self._receber)

        while not self._parar.is_set():
            try:
                descritor, confirmacao = self._pendentes.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._executar(descritor, confirmacao)
            except Exception:
                # Nada aqui pode derrubar o laço: o trabalhador tem de
                # continuar consumindo depois de qualquer tarefa ruim.
                registrador.exception("erro inesperado na tarefa %s", descritor.id_tarefa)
                try:
                    confirmacao.devolver_para_fila()
                except Exception:  # noqa: BLE001
                    pass
                self._em_andamento = None

    def _receber(self, descritor: DescritorTarefa, confirmacao) -> None:
        """Chamado na thread do IOLoop. Só enfileira — não executa nada aqui."""
        self._pendentes.put((descritor, confirmacao))

    def parar(self, devolver: bool = True) -> None:
        """Desligamento ordenado. Gatilho 1 da migração.

        A ORDEM destas três linhas é o conteúdo do método, e inverter as duas
        primeiras quebra a migração sem quebrar nenhum teste óbvio: enquanto o
        consumo está ligado, este nó continua sendo destino de reentrega. Ele
        devolveria a tarefa à fila e o broker a entregaria de volta a ele
        mesmo, ainda que ele esteja morrendo. Cancelar primeiro é o que faz a
        tarefa ir para OUTRO trabalhador.
        """
        mensageria.cancelar_consumo(self._canal, self._etiquetas)
        self._etiquetas = []
        if devolver:
            self.devolver_em_andamento("desligamento ordenado do trabalhador")
        self._parar.set()

    def anunciar_catalogo(self) -> None:
        """Publica no catálogo os serviços que este nó oferece.

        Tarefas nativas e o programa legado entram com o MESMO formato de
        metadados. É isso que sustenta a afirmação do enunciado de que o
        legado é "tratado como um serviço como qualquer outro" — não há dois
        registros diferentes, há um formato só.
        """
        for nome in ("monte_carlo_pi", "contar_primos"):
            self._consul.kv_escrever(
                f"minigrid/catalogo/{nome}",
                {
                    "nome": nome,
                    "tipo": "nativo",
                    "interface": "função Python",
                    "runtime": Runtime.PYTHON.value,
                    "disponivel": True,
                },
            )
        if SERVICO_IMAGEM_CONVERT.disponivel():
            from minigrid.middleware.wrapper_cli import registrar_no_catalogo

            registrar_no_catalogo(self._consul, SERVICO_IMAGEM_CONVERT)
