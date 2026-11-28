"""Migração de tarefa em andamento (requisito E do enunciado).

O enunciado pede que o sistema "seja capaz de migrar uma tarefa em andamento
para outro trabalhador quando o nó original for sobrecarregado ou desligado,
retomando-a a partir do último ponto de verificação salvo".

Três gatilhos, três mecanismos diferentes, e é importante que sejam três:

1. DESLIGAMENTO ORDENADO — o trabalhador sabe que vai morrer e devolve.
2. MORTE ABRUPTA — ninguém devolve nada; o broker reenfileira porque o canal
   caiu, e o vigia do coordenador publica o `migrada`.
3. SOBRECARGA — condição observada entre blocos.

A asserção que realmente importa em todos: o progresso NÃO volta a zero, e o
resultado é igual ao de uma execução sem interrupção. Migrar sem isso seria
trocar correção por disponibilidade.
"""

import threading

import pytest

from conftest import ENDERECO_CONSUL, esperar_ate, mensagens_da_fila
from minigrid.coordenador.vigia import VigiaDeTarefas
from minigrid.middleware import mensageria
from minigrid.middleware.checkpoints import RepositorioCheckpoints
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import identidade_local
from minigrid.tipos import Afinidade, DescritorTarefa, Estado, Runtime
from minigrid.trabalhador.consumidor import Trabalhador
from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

pytestmark = pytest.mark.integracao

# Tarefa longa o bastante para ser interrompida no meio, com checkpoint a cada
# bloco. 20 blocos de 50 ms dão ~1 s de execução.
CODIGO_LONGO = (
    "def executar(entrada, estado, salvar):\n"
    "    import time\n"
    "    i = (estado or {}).get('i', 0)\n"
    "    soma = (estado or {}).get('soma', 0)\n"
    "    while i < 20:\n"
    "        i += 1\n"
    "        soma += i\n"
    "        salvar({'i': i, 'soma': soma}, f'{i/20:.2f}')\n"
    "        time.sleep(0.05)\n"
    "    return {'i': i, 'soma': soma}"
)


def _executar_sem_alarme(descritor, estado, salvar, limite_segundos=300):
    """Igual ao de `test_trabalhador`: sem SIGALRM fora da thread principal."""
    import shutil

    import minigrid.trabalhador.executor as ex
    from minigrid.tipos import PedidoDeMigracao, TarefaFalhou

    modulo, diretorio = ex._carregar_modulo(descritor.id_tarefa, descritor.codigo)
    try:
        return getattr(modulo, descritor.ponto_de_entrada)(descritor.entrada, estado, salvar)
    except (PedidoDeMigracao, TarefaFalhou):
        raise
    except Exception as erro:
        raise TarefaFalhou(f"tarefa {descritor.id_tarefa}: {erro}") from erro
    finally:
        shutil.rmtree(diretorio, ignore_errors=True)


def descritor(id_tarefa, codigo=CODIGO_LONGO, **extras):
    campos = {
        "id_tarefa": id_tarefa,
        "runtime": Runtime.PYTHON,
        "afinidade": Afinidade.QUALQUER,
        "codigo": codigo,
        "ponto_de_entrada": "executar",
        "entrada": {},
    }
    campos.update(extras)
    return DescritorTarefa(**campos)


class _No:
    """Um trabalhador em thread, com identidade e detector próprios."""

    def __init__(self, conexao, armazem, nome, detector=None):
        identidade = {**identidade_local(), "id": nome, "runtimes": ["python"]}
        self.detector = detector or DetectorSobrecarga()
        self.trabalhador = Trabalhador(
            ClienteConsul(ENDERECO_CONSUL),
            conexao,
            armazem,
            identidade,
            detector=self.detector,
            executor=_executar_sem_alarme,
        )
        self._thread = threading.Thread(target=self.trabalhador.iniciar, daemon=True)

    def iniciar(self):
        self._thread.start()
        return self

    def sigterm(self):
        """Desligamento ordenado: gatilho 1."""
        self.trabalhador.parar(devolver=True)

    def parar(self):
        self.trabalhador.parar(devolver=False)


@pytest.fixture
def grade(conexao, canal, armazem, consul):
    """Observador de eventos e fábrica de nós. Nenhum nó sobe por padrão."""
    eventos: list = []
    observador = conexao.channel()
    mensageria.assinar_eventos(observador, "tarefa.#", eventos.append)

    nos: list[_No] = []

    class Grade:
        pass

    g = Grade()
    g.eventos, g.canal, g.armazem, g.consul, g.conexao = (eventos, canal, armazem, consul, conexao)
    g.checkpoints = RepositorioCheckpoints(consul)

    def no(nome, detector=None):
        novo = _No(conexao, armazem, nome, detector).iniciar()
        nos.append(novo)
        return novo

    def submeter(desc):
        mensageria.publicar_tarefa(canal, desc)
        return desc.id_tarefa

    def estados_de(id_tarefa):
        return [e.estado for e in eventos if e.id_tarefa == id_tarefa]

    def tarefa_nao_se_perdeu():
        """A mensagem está na fila OU em voo para um consumidor.

        As duas contam como "não se perdeu". Olhar só a contagem da fila daria
        zero quando o `nack` reentregou na hora ao mesmo consumidor, que ainda
        estava ativo — e o teste concluiria perda onde houve reentrega.
        """
        return (
            mensagens_da_fila(mensageria.nome_fila(Runtime.PYTHON, Afinidade.QUALQUER))["total"]
            >= 1
        )

    g.no, g.submeter, g.estados_de, g.tarefa_nao_se_perdeu = (
        no,
        submeter,
        estados_de,
        tarefa_nao_se_perdeu,
    )
    yield g

    for n in nos:
        n.parar()
    try:
        observador.close()
    except Exception:  # noqa: BLE001
        pass


# --- gatilho 1: desligamento ordenado ------------------------------------


def test_sigterm_devolve_a_tarefa_a_fila_e_publica_migrada(grade):
    no = grade.no("no-a")
    id_t = grade.submeter(descritor("m-sigterm"))
    assert esperar_ate(lambda: Estado.EM_EXECUCAO in grade.estados_de(id_t), limite_s=15)

    no.sigterm()
    assert esperar_ate(lambda: Estado.MIGRADA in grade.estados_de(id_t), limite_s=15)
    assert esperar_ate(grade.tarefa_nao_se_perdeu, limite_s=15), "a tarefa se perdeu"


def test_tarefa_migrada_retoma_do_checkpoint_e_nao_do_zero(grade):
    """A asserção central do requisito E."""
    no_a = grade.no("no-a")
    id_t = grade.submeter(descritor("m-retoma"))

    # Espera progresso real antes de interromper: interromper antes do primeiro
    # checkpoint provaria apenas que a tarefa recomeça.
    assert esperar_ate(
        lambda: (
            (grade.checkpoints.carregar(id_t) or None) is not None
            and grade.checkpoints.carregar(id_t).progresso >= "0.20"
        ),
        limite_s=20,
    )
    progresso_antes = grade.checkpoints.carregar(id_t).progresso
    no_a.sigterm()
    assert esperar_ate(lambda: Estado.MIGRADA in grade.estados_de(id_t), limite_s=15)

    grade.no("no-b")
    assert esperar_ate(lambda: Estado.CONCLUIDA in grade.estados_de(id_t), limite_s=30)

    # O progresso reportado nunca regrediu abaixo do que já havia sido salvo.
    progressos = [
        e.progresso
        for e in grade.eventos
        if e.id_tarefa == id_t and e.estado is Estado.EM_EXECUCAO and e.trabalhador == "no-b"
    ]
    assert progressos, "o segundo nó não reportou progresso"
    assert min(progressos) >= float(progresso_antes) - 0.01


def test_resultado_apos_migracao_e_igual_ao_sem_migracao(grade):
    """Migrar não pode trocar correção por disponibilidade."""
    import json

    # UM nó por vez, de propósito. Com dois consumidores ativos a tarefa pode
    # cair em qualquer um, e o SIGTERM no nó errado não interromperia nada —
    # o teste passaria ou falharia conforme o escalonamento do broker.
    no_base = grade.no("no-direto")
    direto = grade.submeter(descritor("m-direto"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in grade.estados_de(direto), limite_s=30)
    esperado = json.loads(grade.armazem.ler(f"s3://minigrid/resultados/{direto}"))
    no_base.parar()

    # Mesma tarefa, agora interrompida no meio.
    no_a = grade.no("no-migra")
    migrado = grade.submeter(descritor("m-migrado"))
    assert esperar_ate(
        lambda: (grade.checkpoints.carregar(migrado) or None) is not None, limite_s=20
    )
    no_a.sigterm()
    assert esperar_ate(lambda: Estado.MIGRADA in grade.estados_de(migrado), limite_s=15)
    grade.no("no-assume")
    assert esperar_ate(lambda: Estado.CONCLUIDA in grade.estados_de(migrado), limite_s=30)

    obtido = json.loads(grade.armazem.ler(f"s3://minigrid/resultados/{migrado}"))
    assert obtido == esperado


def test_o_id_da_tarefa_nao_muda_na_migracao(grade):
    """Transparência de migração: para o cliente é a mesma tarefa."""
    no_a = grade.no("no-a")
    id_t = grade.submeter(descritor("m-id"))
    assert esperar_ate(lambda: Estado.EM_EXECUCAO in grade.estados_de(id_t), limite_s=15)
    no_a.sigterm()
    grade.no("no-b")
    assert esperar_ate(lambda: Estado.CONCLUIDA in grade.estados_de(id_t), limite_s=30)
    assert all(e.id_tarefa == id_t for e in grade.eventos if e.id_tarefa == id_t)


def test_a_migracao_pode_trocar_de_trabalhador(grade):
    """Quem retoma é outro nó, e o evento diz qual."""
    no_a = grade.no("no-origem")
    id_t = grade.submeter(descritor("m-troca"))
    assert esperar_ate(lambda: Estado.EM_EXECUCAO in grade.estados_de(id_t), limite_s=15)
    no_a.sigterm()
    grade.no("no-destino")
    assert esperar_ate(lambda: Estado.CONCLUIDA in grade.estados_de(id_t), limite_s=30)

    conclusao = next(
        e for e in grade.eventos if e.id_tarefa == id_t and e.estado is Estado.CONCLUIDA
    )
    assert conclusao.trabalhador == "no-destino"


# --- gatilho 3: sobrecarga -----------------------------------------------


def test_sobrecarga_devolve_a_tarefa_sem_perder_progresso(grade):
    sobrecarregado = DetectorSobrecarga()
    no_a = grade.no("no-saturado", detector=sobrecarregado)
    id_t = grade.submeter(descritor("m-carga"))

    assert esperar_ate(lambda: (grade.checkpoints.carregar(id_t) or None) is not None, limite_s=20)
    progresso_antes = grade.checkpoints.carregar(id_t).progresso

    # A condição vira verdadeira: o detector é consultado no próximo bloco.
    sobrecarregado.forcar(True)
    assert esperar_ate(lambda: Estado.MIGRADA in grade.estados_de(id_t), limite_s=20)

    checkpoint = grade.checkpoints.carregar(id_t)
    assert checkpoint is not None
    assert checkpoint.progresso >= progresso_antes
    no_a.parar()


def test_tarefa_devolvida_por_sobrecarga_termina_em_no_ocioso(grade):
    saturado = DetectorSobrecarga()
    grade.no("no-cheio", detector=saturado)
    id_t = grade.submeter(descritor("m-carga-2"))
    assert esperar_ate(lambda: (grade.checkpoints.carregar(id_t) or None) is not None, limite_s=20)
    saturado.forcar(True)
    assert esperar_ate(lambda: Estado.MIGRADA in grade.estados_de(id_t), limite_s=20)

    grade.no("no-ocioso")
    assert esperar_ate(lambda: Estado.CONCLUIDA in grade.estados_de(id_t), limite_s=30)


# --- gatilho 2: morte abrupta, detectada pelo vigia ----------------------


class _EleicaoLider:
    def sou_lider(self):
        return True

    def endereco_lider(self):
        return "coordenador-1:50051"


def test_vigia_publica_migrada_quando_o_trabalhador_desaparece(grade):
    """Gatilho 2: ninguém devolve nada; o estado precisa contar a verdade.

    Na morte abrupta o broker reenfileira sozinho e o Consul remove o nó pelo
    TTL. O que NÃO acontece sozinho é o estado deixar de dizer `em_execucao`
    apontando para um trabalhador que já não existe — e um painel mostrando
    execução fantasma é pior que um painel vazio.
    """
    from minigrid.coordenador.servidor import chave_estado

    grade.consul.kv_escrever(
        chave_estado("m-fantasma"),
        {
            "estado": Estado.EM_EXECUCAO.value,
            "progresso": 0.4,
            "trabalhador": "no-que-morreu",
            "arquitetura": "x86_64",
            "detalhe": "",
        },
    )

    vigia = VigiaDeTarefas(grade.consul, grade.canal, _EleicaoLider())
    marcados = vigia.varrer()
    assert "m-fantasma" in marcados
    assert esperar_ate(lambda: Estado.MIGRADA in grade.estados_de("m-fantasma"), limite_s=10)


def test_vigia_nao_mexe_em_tarefa_de_trabalhador_vivo(grade):
    from minigrid.coordenador.servidor import chave_estado
    from minigrid.middleware.descoberta import RegistroTrabalhador

    registro = RegistroTrabalhador(grade.consul, "no-vivo", {"arquitetura": "x86_64"})
    registro.entrar()
    try:
        assert esperar_ate(
            lambda: any(
                i["Service"]["ID"] == "no-vivo"
                for i in grade.consul.servicos_saudaveis("trabalhador")
            )
        )
        grade.consul.kv_escrever(
            chave_estado("m-viva"),
            {
                "estado": Estado.EM_EXECUCAO.value,
                "progresso": 0.4,
                "trabalhador": "no-vivo",
                "arquitetura": "x86_64",
                "detalhe": "",
            },
        )
        assert VigiaDeTarefas(grade.consul, grade.canal, _EleicaoLider()).varrer() == []
    finally:
        registro.sair()


def test_vigia_nao_age_quando_nao_e_lider(grade):
    """Duas réplicas publicando `migrada` duplicariam eventos sem ganho."""
    from minigrid.coordenador.servidor import chave_estado

    class _NaoLider:
        def sou_lider(self):
            return False

        def endereco_lider(self):
            return "outro:50051"

    grade.consul.kv_escrever(
        chave_estado("m-standby"),
        {
            "estado": Estado.EM_EXECUCAO.value,
            "progresso": 0.1,
            "trabalhador": "sumiu",
            "arquitetura": "x86_64",
            "detalhe": "",
        },
    )
    assert VigiaDeTarefas(grade.consul, grade.canal, _NaoLider()).varrer() == []


def test_vigia_ignora_tarefa_que_nao_esta_em_execucao(grade):
    from minigrid.coordenador.servidor import chave_estado

    grade.consul.kv_escrever(
        chave_estado("m-pronta"),
        {
            "estado": Estado.CONCLUIDA.value,
            "progresso": 1.0,
            "trabalhador": "sumiu",
            "arquitetura": "x86_64",
            "detalhe": "",
        },
    )
    assert VigiaDeTarefas(grade.consul, grade.canal, _EleicaoLider()).varrer() == []
