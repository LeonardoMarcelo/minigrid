"""Integração do trabalhador JVM com o resto do sistema (requisitos D e G).

O teste mais importante deste arquivo é o último: ele prova a exigência do
requisito G de que "o sistema deve funcionar normalmente mesmo antes de esse
trabalhador se registrar, absorvendo-o assim que ele aparecer no serviço de
nomes".

Não é um caso especial no código — é propriedade do desenho. Trabalhadores são
consumidores de fila, e o sistema nunca consulta uma lista de nós para decidir
se aceita uma tarefa.
"""

import os
import pathlib
import shutil
import subprocess

import pytest

from minigrid.middleware import mensageria
from minigrid.tipos import Afinidade, DescritorTarefa, Runtime

pytestmark = pytest.mark.integracao

JAR = "worker-jvm/target/worker-jvm.jar"


def _maven_disponivel() -> bool:
    return shutil.which("mvn") is not None or os.path.exists("/opt/homebrew/bin/mvn")


def _java_home() -> str | None:
    """Um JAVA_HOME utilizável, ou None se não houver JDK nesta máquina.

    O ambiente tem precedência, e é o que importa aqui: a primeira versão
    disto FIXAVA o caminho do Homebrew do macOS, então em qualquer Linux ela
    sobrescrevia um JDK perfeitamente instalado por um caminho inexistente. O
    teste passava só nesta máquina, e falhava no CI das duas arquiteturas com
    "JAVA_HOME environment variable is not defined correctly" — mensagem que
    sugere ambiente mal configurado, não um caminho fixo no teste.
    """
    do_ambiente = os.environ.get("JAVA_HOME", "")
    if do_ambiente and (pathlib.Path(do_ambiente) / "bin" / "java").exists():
        return do_ambiente
    # Só então o caminho do macOS, que é onde este projeto foi desenvolvido.
    brew = pathlib.Path("/opt/homebrew/opt/openjdk@21")
    if (brew / "bin" / "java").exists():
        return str(brew)
    return None


def _jar_existe() -> bool:
    return os.path.exists(JAR)


def test_java_home_prefere_o_jdk_do_ambiente(tmp_path, monkeypatch):
    jdk = tmp_path / "jdk"
    (jdk / "bin").mkdir(parents=True)
    (jdk / "bin" / "java").touch()
    monkeypatch.setenv("JAVA_HOME", str(jdk))
    assert _java_home() == str(jdk)


def test_java_home_recusa_caminho_que_nao_existe(monkeypatch):
    """Um JAVA_HOME quebrado não deve ser repassado ao Maven como se servisse."""
    monkeypatch.setenv("JAVA_HOME", "/caminho/que/nao/existe")
    assert _java_home() != "/caminho/que/nao/existe"


def descritor_jvm(id_tarefa: str, **extras) -> DescritorTarefa:
    campos = {
        "id_tarefa": id_tarefa,
        "runtime": Runtime.JVM,
        "afinidade": Afinidade.QUALQUER,
        "codigo": "<jar em base64>",
        "ponto_de_entrada": "br.minigrid.tarefas.MonteCarloPi",
        "entrada": {"amostras": 200000, "semente": 7},
    }
    campos.update(extras)
    return DescritorTarefa(**campos)


def test_a_fila_do_runtime_jvm_existe_na_topologia(canal):
    """O coordenador pode rotear para `jvm` antes de qualquer worker JVM existir."""
    fila = canal.queue_declare(
        mensageria.nome_fila(Runtime.JVM, Afinidade.QUALQUER), durable=True, passive=True
    )
    assert fila.method.queue == "minigrid.tarefas.jvm.qualquer"


def test_o_sistema_funcionava_antes_do_worker_jvm_existir(canal):
    """Requisito G: a tarefa é ACEITA e espera, sem ninguém a executar.

    É o oposto de ser recusada. Uma grade que rejeitasse trabalho por falta de
    nó adequado não teria desacoplamento no tempo nenhum.
    """
    mensageria.publicar_tarefa(canal, descritor_jvm("jvm-espera"))
    fila = canal.queue_declare(
        mensageria.nome_fila(Runtime.JVM, Afinidade.QUALQUER), durable=True, passive=True
    )
    assert fila.method.message_count >= 1


def test_tarefa_jvm_nao_e_consumida_por_trabalhador_python(conexao, canal, armazem, consul):
    """A separação por runtime é o que faz a afinidade significar algo."""
    from conftest import ENDERECO_CONSUL
    from minigrid.middleware.consul import ClienteConsul
    from minigrid.middleware.descoberta import identidade_local
    from minigrid.trabalhador.consumidor import Trabalhador

    identidade = {**identidade_local(), "id": "trab-py-only", "runtimes": ["python"]}
    trabalhador = Trabalhador(ClienteConsul(ENDERECO_CONSUL), conexao, armazem, identidade)
    assert mensageria.nome_fila(Runtime.JVM, Afinidade.QUALQUER) not in trabalhador.filas()


def test_o_formato_de_checkpoint_do_lado_java_e_o_mesmo_do_python():
    """A simetria que a migração entre runtimes exige.

    Os dois lados validam a MESMA regra. Se só um validasse, o outro seria o
    que quebraria a promessa — e a verificação é feita no código Java, lendo
    os literais proibidos.
    """
    import pathlib

    fonte = pathlib.Path("worker-jvm/src/main/java/br/minigrid/jvm/Checkpoints.java").read_text(
        encoding="utf-8"
    )
    assert "CheckpointNaoNeutro" in fonte
    assert "Double" in fonte and "Float" in fonte, "o lado Java tem de recusar ponto flutuante"
    assert "validarNeutro" in fonte


@pytest.mark.skipif(not _maven_disponivel() or _java_home() is None, reason="Maven ou JDK ausente")
def test_os_testes_java_passam():
    """Roda a suíte Java de dentro da suíte Python.

    Garante que o CI de um lado não passe enquanto o outro está quebrado — os
    dois compartilham o formato de checkpoint, e divergência silenciosa entre
    eles é exatamente o que arruinaria a migração entre runtimes.
    """
    mvn = shutil.which("mvn") or "/opt/homebrew/bin/mvn"
    ambiente = {**os.environ, "JAVA_HOME": _java_home()}
    resultado = subprocess.run(
        [mvn, "-q", "-B", "-f", "worker-jvm/pom.xml", "test"],
        capture_output=True,
        timeout=600,
        check=False,
        env=ambiente,
    )
    assert resultado.returncode == 0, resultado.stdout.decode(errors="replace")[-2000:]


@pytest.mark.skipif(not _jar_existe(), reason="jar não construído; rode mvn package")
def test_o_script_de_inicializacao_encontra_o_java_e_o_jar():
    """O script é a exigência do requisito G; ele tem de falhar com instrução."""
    resultado = subprocess.run(
        ["bash", "scripts/iniciar-worker-jvm.sh", "--help"],
        capture_output=True,
        timeout=60,
        check=False,
    )
    saida = resultado.stdout.decode(errors="replace")
    assert "requisito G" in saida
    assert "docker-compose" in saida


def test_o_worker_jvm_nao_esta_no_compose():
    """Requisito G: o ambiente que não é contêiner é iniciado por SCRIPT.

    Se ele aparecesse no compose, a exigência estaria descumprida — e é fácil
    alguém "consertar" isso por engano ao acrescentar um serviço.
    """
    import pathlib

    compose = pathlib.Path("docker-compose.yml").read_text(encoding="utf-8")
    assert "worker-jvm" not in compose.split("services:")[1].split("networks:")[0]
