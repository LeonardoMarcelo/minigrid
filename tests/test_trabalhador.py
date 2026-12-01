"""Trabalhador completo: consumo, execução, eventos e resultado idempotente.

O teste que mais importa aqui é o da REENTREGA (Foco de Revisão 2). O RabbitMQ
entrega "ao menos uma vez" por definição: uma tarefa pode ser executada duas
vezes, e o sistema tem de terminar com um resultado só. A garantia não vem de
deduplicação — vem do caminho de gravação ser derivado só do identificador, o
que torna a segunda execução uma sobrescrita.

E o teste do desacoplamento no tempo: tarefa com afinidade que ninguém atende
espera na fila em vez de ser recusada. É o requisito C em uma asserção.
"""

import os
import threading

import pytest

from conftest import ENDERECO_CONSUL, esperar_ate
from minigrid.middleware import mensageria
from minigrid.middleware.consul import ClienteConsul
from minigrid.middleware.descoberta import identidade_local
from minigrid.tipos import Afinidade, DescritorTarefa, Estado, Runtime
from minigrid.trabalhador.consumidor import Trabalhador
from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

pytestmark = pytest.mark.integracao

CODIGO_RAPIDO = (
    "def executar(entrada, estado, salvar):\n"
    "    salvar({'passo': 1}, '0.50')\n"
    "    return {'valor': entrada.get('x', 0) * 2}"
)
CODIGO_EXPLODE = "def executar(entrada, estado, salvar):\n    raise ValueError('explodiu')"
CODIGO_LONGO = (
    "def executar(entrada, estado, salvar):\n"
    "    i = (estado or {}).get('i', 0)\n"
    "    while i < 40:\n"
    "        i += 1\n"
    "        salvar({'i': i}, f'{i/40:.2f}')\n"
    "        import time; time.sleep(0.05)\n"
    "    return {'i': i}"
)


def _executar_sem_alarme(descritor, estado, salvar, limite_segundos=300):
    """Executa a tarefa sem o limite de tempo por SIGALRM.

    O trabalhador real exige a thread principal, porque SIGALRM só é entregue
    lá. Aqui ele roda em thread auxiliar, então o limite de tempo é substituído
    — e isso é honesto porque o limite tem os seus próprios testes, na thread
    principal, em `test_executor.py`. O que estes testes verificam é o ciclo de
    consumo, publicação e confirmação.

    Injetado por parâmetro e não por monkeypatch: patch de atributo de módulo
    não sobrevive a dois testes com threads simultâneas, e já quebrou um teste
    por isso.
    """
    import shutil

    import minigrid.trabalhador.executor as ex
    from minigrid.tipos import PedidoDeMigracao, TarefaFalhou

    modulo, diretorio = ex._carregar_modulo(descritor.id_tarefa, descritor.codigo)
    try:
        ponto = getattr(modulo, descritor.ponto_de_entrada, None)
        if not callable(ponto):
            raise TarefaFalhou(f"tarefa {descritor.id_tarefa}: sem ponto de entrada")
        return ponto(descritor.entrada, estado, salvar)
    except (PedidoDeMigracao, TarefaFalhou):
        raise
    except Exception as erro:
        raise TarefaFalhou(f"tarefa {descritor.id_tarefa}: {erro}") from erro
    finally:
        shutil.rmtree(diretorio, ignore_errors=True)


def descritor(id_tarefa, codigo=CODIGO_RAPIDO, **extras):
    campos = {
        "id_tarefa": id_tarefa,
        "runtime": Runtime.PYTHON,
        "afinidade": Afinidade.QUALQUER,
        "codigo": codigo,
        "ponto_de_entrada": "executar",
        "entrada": {"x": 21},
    }
    campos.update(extras)
    return DescritorTarefa(**campos)


class _Sistema:
    """Um trabalhador de verdade rodando em thread, com eventos observáveis.

    O trabalhador real exige a thread principal (SIGALRM), então aqui ele roda
    em thread auxiliar com o limite de tempo desligado. O que está sendo
    testado é o ciclo de consumo e publicação, não o limite de tempo — esse
    tem os seus testes em `test_executor.py`, na thread principal.
    """

    def __init__(self, conexao, canal, armazem, consul, **extras):
        self.consul, self.canal, self.armazem = consul, canal, armazem
        self.eventos: list = []
        self._canal_observador = conexao.channel()
        mensageria.assinar_eventos(self._canal_observador, "tarefa.#", self.eventos.append)

        identidade = {**identidade_local(), "id": "trab-teste", "runtimes": ["python", "legado"]}
        identidade.update(extras.pop("identidade", {}))
        self.trabalhador = Trabalhador(
            ClienteConsul(ENDERECO_CONSUL),
            conexao,
            armazem,
            identidade,
            executor=_executar_sem_alarme,
            **extras,
        )
        self._thread = threading.Thread(target=self.trabalhador.iniciar, daemon=True)

    def iniciar(self):
        self._thread.start()
        return self

    def parar(self):
        self.trabalhador.parar(devolver=False)
        try:
            self._canal_observador.close()
        except Exception:  # noqa: BLE001
            pass

    def estados_de(self, id_tarefa):
        return [e.estado for e in self.eventos if e.id_tarefa == id_tarefa]

    def submeter(self, desc):
        mensageria.publicar_tarefa(self.canal, desc)
        return desc.id_tarefa


@pytest.fixture
def sistema(conexao, canal, armazem, consul):
    s = _Sistema(conexao, canal, armazem, consul).iniciar()
    yield s
    s.parar()


def test_tarefa_submetida_e_executada_e_o_resultado_fica_disponivel(sistema):
    sistema.submeter(descritor("t-exec-1"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-exec-1"), limite_s=20)
    conteudo = sistema.armazem.ler("s3://minigrid/resultados/t-exec-1")
    assert b"42" in conteudo


def test_a_sequencia_de_estados_termina_em_concluida(sistema):
    sistema.submeter(descritor("t-exec-2"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-exec-2"), limite_s=20)
    estados = sistema.estados_de("t-exec-2")
    assert estados[0] is Estado.EM_EXECUCAO
    assert estados[-1] is Estado.CONCLUIDA


def test_o_evento_carrega_a_arquitetura_de_quem_executou(sistema):
    """A prova de heterogeneidade viaja em cada evento (requisito D)."""
    import platform

    sistema.submeter(descritor("t-arq"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-arq"), limite_s=20)
    deste = [e for e in sistema.eventos if e.id_tarefa == "t-arq"]
    assert all(e.arquitetura == platform.machine() for e in deste)
    assert all(e.trabalhador == "trab-teste" for e in deste)


def test_tarefa_que_falha_vira_falhou_e_o_trabalhador_segue_vivo(sistema):
    sistema.submeter(descritor("t-ruim", codigo=CODIGO_EXPLODE))
    assert esperar_ate(lambda: Estado.FALHOU in sistema.estados_de("t-ruim"), limite_s=20)

    # O trabalhador continua consumindo: é a parte que mais importa.
    sistema.submeter(descritor("t-bom"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-bom"), limite_s=20)


def test_tarefa_que_falha_nao_volta_para_a_fila(sistema):
    """Falha de CÓDIGO não se resolve reentregando — viraria laço infinito."""
    sistema.submeter(descritor("t-ruim-2", codigo=CODIGO_EXPLODE))
    assert esperar_ate(lambda: Estado.FALHOU in sistema.estados_de("t-ruim-2"), limite_s=20)
    fila = sistema.canal.queue_declare(
        mensageria.nome_fila(Runtime.PYTHON, Afinidade.QUALQUER), durable=True, passive=True
    )
    assert fila.method.message_count == 0


def test_reentrega_da_mesma_tarefa_nao_duplica_o_resultado(sistema):
    """Foco de revisão 2: at-least-once do broker não pode virar dois resultados.

    A garantia não é deduplicação: é o caminho de gravação ser derivado só do
    identificador, o que faz a segunda execução sobrescrever a primeira.
    """
    sistema.submeter(descritor("t-dup"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-dup"), limite_s=20)
    primeiro = sistema.armazem.ler("s3://minigrid/resultados/t-dup")

    # Reentrega literal: a mesma tarefa, publicada de novo.
    sistema.submeter(descritor("t-dup"))
    assert esperar_ate(
        lambda: sistema.estados_de("t-dup").count(Estado.CONCLUIDA) >= 2, limite_s=20
    )
    assert sistema.armazem.ler("s3://minigrid/resultados/t-dup") == primeiro


def test_trabalhador_so_consome_as_filas_dos_seus_runtimes(conexao, canal, armazem, consul):
    identidade = {**identidade_local(), "id": "trab-py", "runtimes": ["python"]}
    t = Trabalhador(ClienteConsul(ENDERECO_CONSUL), conexao, armazem, identidade)
    filas = t.filas()
    assert mensageria.nome_fila(Runtime.JVM, Afinidade.QUALQUER) not in filas
    assert mensageria.nome_fila(Runtime.PYTHON, Afinidade.QUALQUER) in filas


def test_trabalhador_nao_consome_a_fila_da_outra_arquitetura(conexao, canal, armazem, consul):
    """É esta exclusão que faz a afinidade significar algo."""
    identidade = {**identidade_local(), "id": "trab-x", "runtimes": ["python"]}
    identidade["arquitetura"] = "x86_64"
    t = Trabalhador(ClienteConsul(ENDERECO_CONSUL), conexao, armazem, identidade)
    filas = t.filas()
    assert mensageria.nome_fila(Runtime.PYTHON, Afinidade.AMD64) in filas
    assert mensageria.nome_fila(Runtime.PYTHON, Afinidade.ARM64) not in filas


def test_tarefa_com_afinidade_que_ninguem_atende_espera_na_fila(sistema):
    """Foco de revisão 1, na prática: desacoplamento no tempo do requisito C."""
    import platform

    outra = Afinidade.AMD64 if platform.machine() == "aarch64" else Afinidade.ARM64
    sistema.submeter(descritor("t-espera", afinidade=outra))

    assert esperar_ate(
        lambda: (
            sistema.canal.queue_declare(
                mensageria.nome_fila(Runtime.PYTHON, outra), durable=True, passive=True
            ).method.message_count
            == 1
        ),
        limite_s=10,
    )
    assert Estado.EM_EXECUCAO not in sistema.estados_de("t-espera")


def test_checkpoint_e_removido_ao_concluir(sistema):
    """Checkpoint de tarefa concluída é lixo que confundiria uma retomada."""
    from minigrid.middleware.checkpoints import RepositorioCheckpoints

    sistema.submeter(descritor("t-limpa"))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-limpa"), limite_s=20)
    assert RepositorioCheckpoints(sistema.consul).carregar("t-limpa") is None


def test_progresso_e_divulgado_durante_a_execucao(sistema):
    """O painel precisa ver movimento, não só o fim."""
    sistema.submeter(descritor("t-prog", codigo=CODIGO_LONGO))
    assert esperar_ate(
        lambda: any(
            0.0 < e.progresso < 1.0
            for e in sistema.eventos
            if e.id_tarefa == "t-prog" and e.estado is Estado.EM_EXECUCAO
        ),
        limite_s=20,
    )
    sistema.trabalhador.parar(devolver=True)


def test_catalogo_anuncia_nativos_e_legado_no_mesmo_formato(sistema):
    """Requisito A: o legado é "um serviço como qualquer outro" — mesmo formato."""
    sistema.trabalhador.anunciar_catalogo()
    nativo = sistema.consul.kv_ler("minigrid/catalogo/monte_carlo_pi")
    assert nativo["tipo"] == "nativo"
    assert set(nativo) >= {"nome", "tipo", "interface", "disponivel"}

    from minigrid.middleware.wrapper_cli import SERVICO_IMAGEM_CONVERT

    if SERVICO_IMAGEM_CONVERT.disponivel():
        legado = sistema.consul.kv_ler("minigrid/catalogo/imagem-convert")
        assert legado["tipo"] == "legado"
        # As MESMAS chaves do nativo: é isso que "como qualquer outro" significa.
        assert set(legado) >= {"nome", "tipo", "interface", "disponivel"}


def test_detector_de_sobrecarga_usa_as_cpus_do_cgroup():
    """Dentro de um contêiner a carga do host mentiria sobre a saturação."""
    d = DetectorSobrecarga(limiar_carga=2.0)
    assert d._cpus >= 0.1
    assert d.carga_por_cpu() >= 0.0
    d.forcar(True)
    assert d.sobrecarregado()
    d.forcar(False)


# --- entrada vinda do armazém de blobs (requisito E) ---------------------


def test_entrada_grande_e_rebaixada_do_armazem(sistema):
    """O descritor traz uma REFERÊNCIA; o trabalhador materializa o conteúdo.

    É o caminho que torna verdadeira a afirmação do relatório de que os dados
    de entrada são reestabelecidos no destino: o nó que assume uma tarefa
    migrada não herda arquivo nenhum, ele rebaixa por esta URI.
    """
    uri = sistema.armazem.gravar("entradas/t-grande", b"conteudo-de-entrada", "text/plain")

    codigo = (
        "def executar(entrada, estado, salvar):\n"
        "    with open(entrada['caminho_local'], 'rb') as f:\n"
        "        return {'lido': f.read().decode()}"
    )
    sistema.submeter(
        descritor("t-entrada", codigo=codigo, entrada={"uri": uri, "nome_arquivo": "dados.txt"})
    )
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-entrada"), limite_s=20)
    resultado = sistema.armazem.ler("s3://minigrid/resultados/t-entrada")
    assert b"conteudo-de-entrada" in resultado


def test_entrada_sem_uri_continua_viajando_na_mensagem(sistema):
    """Entrada pequena não paga a ida ao armazém."""
    codigo = "def executar(entrada, estado, salvar):\n    return {'x': entrada['x'] * 2}"
    sistema.submeter(descritor("t-inline", codigo=codigo, entrada={"x": 21}))
    assert esperar_ate(lambda: Estado.CONCLUIDA in sistema.estados_de("t-inline"), limite_s=20)
    assert b"42" in sistema.armazem.ler("s3://minigrid/resultados/t-inline")


def test_trabalhador_que_sobe_depois_consome_o_que_estava_esperando(
    conexao, canal, armazem, consul
):
    """Requisito G, a segunda metade: o sistema ABSORVE o nó quando ele aparece.

    A tabela de conformidade afirmava isto e apontava para o mesmo teste da
    primeira metade — `test_o_sistema_funcionava_antes_do_worker_jvm_existir`,
    que verifica apenas `message_count >= 1`, ou seja, que a tarefa ESPERA.
    Provava que ela não é recusada, e nada sobre ser absorvida depois. A
    segunda metade não tinha prova nenhuma; esta é ela.

    A ordem aqui é o teste: publica com ninguém consumindo, confirma que a
    tarefa está parada na fila, e SÓ ENTÃO liga o trabalhador. Se a absorção
    dependesse de o nó existir antes da submissão, isto falharia.
    """
    sistema = _Sistema(conexao, canal, armazem, consul)  # construído, NÃO iniciado
    try:
        sistema.submeter(descritor("t-absorvida"))

        # Ninguém consumindo: a tarefa tem de estar parada na fila durável.
        assert esperar_ate(
            lambda: (
                canal.queue_declare(
                    mensageria.nome_fila(Runtime.PYTHON, Afinidade.QUALQUER),
                    durable=True,
                    passive=True,
                ).method.message_count
                >= 1
            ),
            limite_s=10,
        ), "a tarefa não ficou esperando na fila"
        assert Estado.EM_EXECUCAO not in sistema.estados_de("t-absorvida")

        # Agora o nó aparece. Ninguém reconfigura nada, ninguém resubmete.
        sistema.iniciar()

        assert esperar_ate(
            lambda: Estado.CONCLUIDA in sistema.estados_de("t-absorvida"), limite_s=25
        ), (
            "o trabalhador subiu e NÃO absorveu a tarefa que já esperava — "
            "é a segunda metade do requisito G"
        )
        assert b"42" in armazem.ler("s3://minigrid/resultados/t-absorvida")
    finally:
        sistema.parar()


# --- o caminho de PRODUÇÃO do detector de sobrecarga -----------------------
# O terceiro gatilho de migração do requisito E era verificado apenas no seu
# modo de encenação: os dois testes de migração por sobrecarga chamam
# `forcar(True)`, e o único teste do detector assertava `_cpus >= 0.1` e
# `carga_por_cpu() >= 0.0` — que passariam com qualquer implementação.
#
# Medi: trocar `sobrecarregado()` por `return self._forcado`, apagando a
# detecção real inteira, deixava a suíte verde.


def test_sobrecarregado_dispara_pela_carga_real_sem_forcar():
    """Limiar abaixo da carga atual: o veredito vem do cgroup, não do gancho."""
    from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

    # Limiar negativo é menor que qualquer carga possível, inclusive zero, e
    # não depende de a máquina estar ocupada no momento do teste — o que
    # tornaria o teste intermitente.
    detector = DetectorSobrecarga(limiar_carga=-1.0)
    assert not detector._forcado, "o gancho de encenação não deve estar ligado"
    assert detector.sobrecarregado(), (
        "com limiar abaixo da carga medida, o detector tem de acusar sobrecarga "
        "pelo caminho de produção"
    )


def test_nao_sobrecarregado_com_limiar_inalcancavel():
    """E o contrário: limiar altíssimo não acusa nada.

    Com os dois testes juntos, uma implementação que devolvesse constante —
    `True` ou `False` — falha em um deles. Era o que faltava.
    """
    from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

    detector = DetectorSobrecarga(limiar_carga=10_000.0)
    assert not detector.sobrecarregado()


def test_carga_por_cpu_divide_pelas_cpus_do_cgroup():
    """A divisão é o ponto: `loadavg` cru num contêinerlimitado mentiria.

    Um contêiner com `cpus: 0.5` num host de 10 núcleos vê o loadavg do HOST.
    Sem dividir pelo que o cgroup concede, o detector acharia que está
    tranquilo enquanto a sua fatia está saturada.
    """
    from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

    detector = DetectorSobrecarga()
    assert detector._cpus > 0
    esperado = os.getloadavg()[0] / detector._cpus
    assert abs(detector.carga_por_cpu() - esperado) < 1e-9


# ---------------------------------------------------------------------------
# O terceiro gatilho não pode virar laço.
#
# Medido na AWS, em `docker compose logs trabalhador`, 8532 entregas da MESMA
# mensagem numa fila com 3 publicações:
#
#   devolvendo tarefa 75664e... à fila: carga por CPU acima de 2.0
#   tarefa 75664e... retomada de 0.74
#   devolvendo tarefa 75664e... à fila: carga por CPU acima de 2.0
#   tarefa 75664e... retomada de 0.74
#   ... (a cada ~90ms, indefinidamente)
#
# O gatilho de sobrecarga devolve a tarefa à fila; o MESMO trabalhador — que
# era o único consumidor apto — a pega de volta; a carga segue alta porque
# nada mudou; e devolve outra vez. O nó queima CPU em ida e volta de
# checkpoint em vez de executar, e a carga alta se autoalimenta.
#
# Devolver trabalho só ajuda se houver OUTRO nó para pegá-lo. Como o
# trabalhador não tem como saber disso, a defesa é temporal: depois de pedir
# migração uma vez, ele espera antes de pedir de novo. Se ninguém assumiu
# naquela janela, executar aqui é melhor que ricochetear.


def test_sobrecarga_nao_pede_migracao_em_laco():
    """Dois pedidos seguidos, com a carga sempre alta, viram um só."""
    from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

    agora = [1000.0]
    # `limiar_carga=-1.0` mantém a carga SEMPRE acima do limiar, que é
    # exatamente a condição do laço observado.
    detector = DetectorSobrecarga(
        limiar_carga=-1.0, espera_entre_pedidos=60.0, relogio=lambda: agora[0]
    )

    assert detector.sobrecarregado(), "o primeiro pedido tem de passar"
    assert not detector.sobrecarregado(), (
        "o segundo pedido imediato é o laço: a carga não mudou e devolver de "
        "novo só ricocheteia a tarefa"
    )

    agora[0] += 30.0
    assert not detector.sobrecarregado(), "ainda dentro da janela de espera"

    agora[0] += 31.0
    assert detector.sobrecarregado(), (
        "passada a janela, pedir de novo é legítimo: o nó segue saturado e "
        "pode ter aparecido outro nó capaz de assumir"
    )


def test_sobrecarga_sem_carga_alta_nao_consome_a_janela():
    """A janela só começa quando um pedido de fato acontece."""
    from minigrid.trabalhador.sobrecarga import DetectorSobrecarga

    agora = [1000.0]
    detector = DetectorSobrecarga(
        limiar_carga=10_000.0, espera_entre_pedidos=60.0, relogio=lambda: agora[0]
    )

    assert not detector.sobrecarregado()
    assert not detector.sobrecarregado()

    # Carga sobe acima do limiar: o pedido tem de sair NA HORA, sem esperar
    # uma janela que nunca foi aberta.
    detector.limiar = -1.0
    assert detector.sobrecarregado()
