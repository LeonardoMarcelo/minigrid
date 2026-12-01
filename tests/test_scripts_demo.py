"""Verifica os scripts que entram no vídeo da demonstração.

Por que isto existe: a cena 2 do `demo.sh` tinha um `python3 -c` com aspas
escapadas dentro de uma f-string, que é erro de sintaxe. O comando terminava
em `|| true`, então o erro era engolido e a cena simplesmente não mostrava a
prova que ela anuncia — a tarefa passando pela fila. Rodou várias vezes sem
ninguém notar, e o docstring de `mostrar_coordenadores.py` já advertia contra
exatamente esse erro.

O teste central aqui é `test_trechos_python_embutidos_compilam`: ele extrai
todo `python3 -c '...'` do `demo.sh` e compila. Qualquer one-liner novo que
não seja sintaticamente válido falha na suíte, não na gravação.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
DEMO = RAIZ / "scripts" / "demo.sh"
LIB = RAIZ / "scripts" / "lib"


def _rodar(script: pathlib.Path, entrada: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        input=entrada,
        capture_output=True,
        text=True,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# O teste que pega a classe do defeito.


def test_trechos_python_embutidos_compilam() -> None:
    """Todo `python3 -c '...'` do demo.sh tem de ser Python válido.

    Aspas escapadas dentro de f-string são o erro que motivou este teste, e
    ele é invisível na leitura: o shell aceita, o Python recusa, e o `|| true`
    esconde.
    """
    texto = DEMO.read_text(encoding="utf-8")
    # Os trechos vivem entre `python3 -c '` e a próxima aspa simples, porque
    # aspa simples não pode aparecer dentro de uma string shell delimitada por
    # aspa simples — a delimitação é, por construção, inequívoca.
    trechos = re.findall(r"python3 -c '([^']*)'", texto)
    assert trechos, "nenhum trecho encontrado: o padrão de busca ficou defasado"

    quebrados = []
    for trecho in trechos:
        try:
            compile(trecho, "<demo.sh>", "exec")
        except SyntaxError as erro:
            quebrados.append(f"{trecho[:60]}... -> {erro.msg}")
    assert not quebrados, "trechos inválidos em demo.sh:\n  " + "\n  ".join(quebrados)


def test_nenhum_trecho_embutido_usa_aspas_escapadas() -> None:
    """`\\"` dentro de `python3 -c '...'` não tem como estar certo.

    A aspa simples já delimita o trecho, então aspa dupla dentro dele não
    precisa de escape. Se há `\\"`, alguém copiou de um contexto com outra
    delimitação — foi assim que o defeito nasceu.
    """
    trechos = re.findall(r"python3 -c '([^']*)'", DEMO.read_text(encoding="utf-8"))
    com_escape = [t[:70] for t in trechos if '\\"' in t]
    assert not com_escape, "aspas escapadas sem necessidade:\n  " + "\n  ".join(com_escape)


# ---------------------------------------------------------------------------
# Os formatadores à parte, que é onde a lógica deve morar.


def test_mostrar_fila_relata_o_que_a_cena_precisa() -> None:
    saida = _rodar(
        LIB / "mostrar_fila.py",
        json.dumps(
            {
                "name": "minigrid.tarefas.python.qualquer",
                "durable": True,
                "consumers": 2,
                "messages_ready": 3,
                "messages_unacknowledged": 1,
                "message_stats": {"publish": 42, "deliver_get": 39},
            }
        ),
    )
    assert saida.returncode == 0, saida.stderr
    texto = saida.stdout
    assert "minigrid.tarefas.python.qualquer" in texto
    assert "durável" in texto
    assert "esperando=3" in texto
    assert "em_voo=1" in texto
    assert "consumidores=2" in texto
    # O contador acumulado é o que não depende de corrida: ele só cresce.
    assert "publicadas=42" in texto


def test_mostrar_fila_avisa_quando_a_fila_nao_e_duravel() -> None:
    """Fila não durável invalidaria a afirmação central do requisito C."""
    saida = _rodar(
        LIB / "mostrar_fila.py",
        json.dumps({"name": "f", "durable": False, "consumers": 0}),
    )
    assert saida.returncode == 0, saida.stderr
    assert "NÃO durável" in saida.stdout


def test_mostrar_fila_sobrevive_a_fila_inexistente() -> None:
    """A API devolve um objeto de erro quando a fila não existe.

    Durante a gravação isso aparece como fila que ainda não foi declarada; o
    script tem de dizer isso em vez de estourar um traceback na tela.
    """
    saida = _rodar(LIB / "mostrar_fila.py", json.dumps({"error": "Object Not Found"}))
    assert saida.returncode != 0
    assert "não encontrada" in saida.stdout


def test_mostrar_fila_sobrevive_a_resposta_ilegivel() -> None:
    saida = _rodar(LIB / "mostrar_fila.py", "<html>401 Unauthorized</html>")
    assert saida.returncode != 0
    assert "ilegível" in saida.stdout


def test_mostrar_coordenadores_marca_apenas_um_lider() -> None:
    """Duas réplicas, uma líder — a afirmação do requisito F."""
    entrada = json.dumps(
        [
            {
                "Service": {
                    "ID": "coordenador-1",
                    "Address": "coordenador-1",
                    "Port": 50051,
                    "Tags": [],
                }
            },
            {
                "Service": {
                    "ID": "coordenador-2",
                    "Address": "coordenador-2",
                    "Port": 50051,
                    "Tags": ["lider"],
                }
            },
        ]
    )
    saida = _rodar(LIB / "mostrar_coordenadores.py", entrada)
    assert saida.returncode == 0, saida.stderr
    assert saida.stdout.count("LÍDER") == 1
    assert "standby" in saida.stdout


def test_mostrar_coordenadores_sobrevive_a_resposta_ilegivel() -> None:
    saida = _rodar(LIB / "mostrar_coordenadores.py", "nao e json")
    assert saida.returncode != 0
    assert "ilegível" in saida.stdout


# ---------------------------------------------------------------------------
# Garantias sobre o roteiro em si.


def test_demo_nao_depende_do_ambiente_virtual() -> None:
    """Não há `.venv` nas instâncias EC2, que é onde o vídeo é gravado.

    Olha código, não comentário: o comentário no script explica justamente
    por que o venv não é usado, e vetá-lo apagaria a explicação.
    """
    codigo = [
        linha
        for linha in DEMO.read_text(encoding="utf-8").splitlines()
        if not linha.lstrip().startswith("#")
    ]
    assert not [linha for linha in codigo if ".venv" in linha]


def test_demo_cobre_as_cinco_cenas_exigidas() -> None:
    texto = DEMO.read_text(encoding="utf-8")
    for n in range(1, 6):
        assert f"quer_cena {n}" in texto, f"cena {n} ausente do demo.sh"


def test_demo_resolve_o_lider_em_vez_de_supor() -> None:
    """Parar `coordenador-1` por suposição derrubava o standby metade das vezes."""
    texto = DEMO.read_text(encoding="utf-8")
    assert "minigrid-coordenador-1" not in texto
    assert "ler_lider" in texto


def test_demo_usa_sinal_abrupto_na_cena_da_eleicao() -> None:
    """A narração fala de expiração de TTL, que só acontece com SIGKILL."""
    texto = DEMO.read_text(encoding="utf-8")
    assert "docker kill" in texto


def test_demo_detecta_migracao_pelo_trabalhador_nao_pela_arquitetura() -> None:
    """Comparar arquitetura declarava migração onde não houve nenhuma.

    Num ensaio real a tarefa caiu no nó ARM, ninguém o desligou, e a cena
    anunciou "retomou em aarch64, no progresso 0.17" — era o MESMO trabalhador
    seguindo em frente. Migração entre nós da mesma arquitetura também não
    mudaria o campo `arquitetura`.
    """
    texto = DEMO.read_text(encoding="utf-8")
    assert "ler_campo trabalhador" in texto
    # O caminho negativo precisa existir E não afirmar migração. Ancoro na
    # frase que o distingue, e no fato de ele mostrar o estado da tarefa —
    # é o estado `migrada` que prova o que o enunciado pede, mesmo quando
    # ninguém retomou dentro da janela.
    assert "ninguém retomou a tarefa" in texto, (
        "sem o caminho negativo, a cena afirma migração que não aconteceu"
    )
    assert "estado da tarefa = $EST" in texto


def test_ajuda_do_demo_nao_vaza_codigo() -> None:
    """A ajuda saía por intervalo fixo de linhas, e o cabeçalho cresceu.

    Acrescentar uma linha de documentação passou a imprimir `set -uo pipefail`
    e a definição de RAIZ junto da ajuda. O extrator agora para no primeiro
    não-comentário, então editar o cabeçalho não quebra mais.
    """
    saida = subprocess.run(
        ["bash", str(DEMO), "--help"], capture_output=True, text=True, timeout=30
    )
    assert saida.returncode == 0, saida.stderr
    vazou = [
        linha
        for linha in saida.stdout.splitlines()
        if linha.startswith(("set ", "RAIZ=", "cd ", ". "))
    ]
    assert not vazou, "a ajuda imprimiu código:\n  " + "\n  ".join(vazou)
    # E tem de continuar documentando as cinco cenas.
    for n in range(1, 6):
        assert f"  {n}  " in saida.stdout, f"cena {n} ausente da ajuda"


def test_demo_aceita_fixar_afinidade() -> None:
    """Fixar a arquitetura impede o nó da outra instância de pegar a tarefa."""
    texto = DEMO.read_text(encoding="utf-8")
    assert "--afinidade)" in texto
    assert 'AFIN=(--afinidade "$AFINIDADE")' in texto


def test_demo_sobe_segundo_trabalhador_para_migracao_num_terminal() -> None:
    """Afinidade sozinha não gera migração — verificado num ensaio real.

    Com `--afinidade amd64` a tarefa foi para a fila da arquitetura local, que
    tem um único consumidor. Desligá-lo devolveu a tarefa à fila, e ela esperou
    o MESMO contêiner voltar, com o mesmo identificador de trabalhador. O
    script relatou "nenhuma migração observada", corretamente. Para haver
    migração é preciso um segundo consumidor apto.
    """
    texto = DEMO.read_text(encoding="utf-8")
    assert "--trabalhador-extra)" in texto
    assert "minigrid-trabalhador-extra" in texto
    # `compose run` porque `container_name` no serviço impede `--scale`.
    assert "docker compose run -d --no-deps --name minigrid-trabalhador-extra" in texto
    # E o extra tem de ser removido no fim, senão ele sobrevive à cena.
    assert "docker rm -f minigrid-trabalhador-extra" in texto


def test_demo_acha_o_conteiner_pela_identidade_do_trabalhador() -> None:
    """Com dois trabalhadores na mesma arquitetura, a arquitetura não distingue."""
    texto = DEMO.read_text(encoding="utf-8")
    assert "conteiner_do_trabalhador" in texto
    assert "{{.Config.Hostname}}" in texto


def test_demo_oferece_limpar_ensaios_anteriores() -> None:
    """Ensaios repetidos bloqueiam a cena seguinte, e isso custou um ensaio.

    Cada tarefa da cena 4 tem 600M amostras e leva uns 6 minutos. Com
    `prefetch=1`, um trabalhador segura uma tarefa só — então a tarefa do
    ensaio seguinte fica ESPERANDO na fila e a cena parece falhar, mesmo com
    tudo funcionando. Medido: `prontas=2 consumidores=1` na fila amd64.
    """
    texto = DEMO.read_text(encoding="utf-8")
    assert "--limpar)" in texto

    # A ORDEM é o conteúdo deste teste: parar, purgar, religar.
    #
    # A purga do RabbitMQ remove só mensagens PRONTAS — a que um trabalhador
    # segura está não-confirmada e sobrevive. Então ele sai primeiro, e tem de
    # ficar fora DURANTE a purga. Com `restart` ele voltava antes dela e pegava
    # a tarefa devolvida, que sobrevivia como não-confirmada: medido na
    # instância, a fila seguia com uma mensagem depois de "limpar".
    bloco = texto[texto.index('if [ "$LIMPAR" = "sim" ]') :]
    bloco = bloco[: bloco.index('if [ "$EXTRA" = "sim" ]')]
    pos_stop = bloco.index("docker stop minigrid-trabalhador")
    pos_purga = bloco.index("/contents")
    pos_start = bloco.index("docker start minigrid-trabalhador")
    assert pos_stop < pos_purga < pos_start, (
        "a purga tem de acontecer com o trabalhador FORA, senão a mensagem "
        "que ele segura sobrevive como não-confirmada"
    )


@pytest.mark.parametrize("script", sorted(LIB.glob("*.py")))
def test_scripts_da_lib_sao_sintaticamente_validos(script: pathlib.Path) -> None:
    compile(script.read_text(encoding="utf-8"), str(script), "exec")


def test_cena3_acompanha_a_tarefa_jvm_ate_o_fim() -> None:
    """O requisito D pede tarefas EXECUTADAS em dois tipos de ambiente.

    Contêiner x86 e contêiner ARM são duas ARQUITETURAS do mesmo tipo; a JVM
    é o segundo TIPO. A cena anunciava a tarefa JVM aceita na fila e parava
    ali — o que prova o requisito C, desacoplamento no tempo, e não o D. Agora
    ela espera o estado terminal e diz quem executou.
    """
    texto = DEMO.read_text(encoding="utf-8")
    assert "executada na JVM" in texto
    assert "nenhum worker JVM consumiu" in texto, (
        "sem o caminho negativo, a cena trava ou mente quando o worker não subiu"
    )
    # E o estado tem de vir do serviço de nomes, não de suposição.
    assert "tarefas/$IDJ/estado" in texto
